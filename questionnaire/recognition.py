from __future__ import annotations

from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, field
from itertools import groupby
from time import perf_counter

import cv2
import numpy as np

from .checkboxes import checkbox_mark_mask, checkbox_outlines, has_stroke_shape, ink_mask
from .engines import (
    ENGINE_NAMES, HYBRID, MODEL_FILES, OPENCV, OPENCV_ENHANCED, EngineConfig, EngineError, Mark, ModelEngine, Region,
)
from .forms import Field, Form
from .handwriting import Handwriting, HandwritingError
from .scans import Scan, ScanIssue, ScanReader, camera_page

POSSIBLE_MARK_RATIO = 0.003
CLEAR_MARK_RATIO = 0.008
SUMMARY_STATUS_HEADERS = ("유효 응답", "무응답", "검토 필요")
MODEL_DISAGREEMENT = "OpenCV와 AI의 자동 판독이 다릅니다."
COMPARISON_HEADERS = (
    "판독 엔진", "장치", "판독 쪽", "자동 판독", "검토 필요", "OpenCV와 응답 차이", "수동 확인과 일치", "판독 시간(초)",
)


@dataclass
class Answer:
    picks: tuple[int, ...] = ()
    raw: str | None = None
    suggestion: str | None = None
    final: str = ""
    pending: bool = False
    note: str = ""


@dataclass
class PageResult:
    scan: Scan
    answers: list[Answer]
    transform: np.ndarray | None = None
    issue: str = ""
    predictions: dict[str, dict[int, tuple[tuple[int, ...], bool]]] = field(default_factory=dict)

    @property
    def pending(self) -> bool:
        return any(answer.pending for answer in self.answers)


@dataclass
class Report:
    form: Form
    pages: list[PageResult] = field(default_factory=list)
    issues: list[ScanIssue] = field(default_factory=list)
    cancelled: bool = False
    engine: str = OPENCV
    comparing: bool = False
    timings: dict[str, EngineTiming] = field(default_factory=dict)


@dataclass
class EngineTiming:
    device: str = "CPU"
    seconds: float = 0.0
    pages: int = 0


class Alignment:
    """Register a scan against static print while ignoring the response areas."""

    def __init__(self, form: Form):
        self.reference = form.reference
        height, width = self.reference.shape
        scale = min(1, 1250 / max(height, width))
        self.size = (round(width * scale), round(height * scale))
        self.small = cv2.resize(self.reference, self.size, interpolation=cv2.INTER_AREA)
        mask = np.full(self.small.shape, 255, np.uint8)
        for item in form.fields:
            for option in item.options:
                box = option.box
                cv2.rectangle(mask, (round(box.x * scale) - 6, round(box.y * scale) - 6),
                              (round((box.x + box.width) * scale) + 6,
                               round((box.y + box.height) * scale) + 6), 0, -1)
        self.mask = mask
        self.static_ink = ((self.small < 180) & (mask > 0)).astype(np.uint8)
        self.static_neighborhood = cv2.dilate(self.static_ink, np.ones((5, 5), np.uint8))
        self.orb = cv2.ORB_create(nfeatures=2100, fastThreshold=12)
        self.points, self.descriptors = self.orb.detectAndCompute(self.small, mask)
        self.matcher = cv2.BFMatcher(cv2.NORM_HAMMING)

    def match_features(self, image: np.ndarray) -> np.ndarray | None:
        if self.descriptors is None:
            return None
        points, descriptors = self.orb.detectAndCompute(image, None)
        if descriptors is None or len(descriptors) < 2:
            return None
        matches = self.matcher.knnMatch(self.descriptors, descriptors, k=2)
        good = [pair[0] for pair in matches if len(pair) == 2 and pair[0].distance < 0.76 * pair[1].distance]
        if len(good) < 12:
            return None
        reference = np.float32([self.points[match.queryIdx].pt for match in good])
        scanned = np.float32([points[match.trainIdx].pt for match in good])
        transform, inliers = cv2.findHomography(scanned, reference, cv2.RANSAC, 3.0)
        if transform is None or not np.isfinite(transform).all():
            return None
        keep = inliers.ravel().astype(bool)
        spread = np.ptp(reference[keep], axis=0) if np.any(keep) else (0, 0)
        width, height = self.size
        if keep.sum() < 10 or keep.mean() < 0.40 or spread[0] < 0.20 * width or spread[1] < 0.20 * height:
            return None
        return transform

    def match_intensity(self, image: np.ndarray) -> np.ndarray | None:
        width, height = self.size
        factor = min(1, 850 / max(width, height))
        size = (round(width * factor), round(height * factor))
        reference = cv2.resize(self.small, size, interpolation=cv2.INTER_AREA)
        scanned = cv2.resize(image, size, interpolation=cv2.INTER_AREA)
        mask = cv2.resize(self.mask, size, interpolation=cv2.INTER_NEAREST)
        criteria = (cv2.TERM_CRITERIA_COUNT | cv2.TERM_CRITERIA_EPS, 60, 1e-5)
        try:
            score, reference_to_scan = cv2.findTransformECC(
                reference, scanned, np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE, criteria, mask
            )
        except cv2.error:
            return None
        if not np.isfinite(score) or score < 0.73:
            return None
        affine = cv2.invertAffineTransform(reference_to_scan)
        affine[:, 2] /= factor
        return np.vstack([affine, [0, 0, 1]])

    def verify(self, image: np.ndarray, transform: np.ndarray | None) -> bool:
        if transform is None or not np.isfinite(transform).all():
            return False
        width, height = self.size
        frame = np.float32([[0, 0], [width, 0], [width, height], [0, height]])
        corners = cv2.perspectiveTransform(frame[None], transform)[0]
        area = cv2.contourArea(corners, oriented=True) / (width * height)
        if not 0.55 < area < 1.65 or np.max(np.abs((corners - frame) / self.size)) > 0.40:
            return False
        scanned = cv2.warpPerspective(image, transform, self.size, borderValue=255)
        scanned_ink = ((scanned < 180) & (self.mask > 0)).astype(np.uint8)
        if not self.static_ink.any() or not scanned_ink.any():
            return False
        scanned_neighborhood = cv2.dilate(scanned_ink, np.ones((5, 5), np.uint8))
        recall = np.count_nonzero(self.static_ink & scanned_neighborhood) / self.static_ink.sum()
        precision = np.count_nonzero(scanned_ink & self.static_neighborhood) / scanned_ink.sum()
        return min(recall, precision) >= 0.63

    def find_small(self, image: np.ndarray) -> np.ndarray | None:
        if np.array_equal(self.small, image):
            return np.eye(3)
        if not self.static_ink.any() or not (image < 180).any():
            return None
        for method in (self.match_features, self.match_intensity):
            transform = method(image)
            if self.verify(image, transform):
                return transform
        return None

    def find(self, scan: np.ndarray, is_camera: bool = False) -> np.ndarray | None:
        if is_camera:
            cropped, to_page = camera_page(scan, self.reference.shape)
            if to_page is not None:
                transform = self.find(cropped)
                if transform is not None:
                    return transform @ to_page
        height, width = scan.shape
        ref_height, ref_width = self.reference.shape
        small_width, small_height = self.size
        small_to_ref = np.diag([ref_width / small_width, ref_height / small_height, 1])
        straight = (
            (None, np.eye(3)),
            (cv2.ROTATE_180, np.array([[-1, 0, width - 1], [0, -1, height - 1], [0, 0, 1]])),
        )
        sideways = (
            (cv2.ROTATE_90_CLOCKWISE, np.array([[0, -1, height - 1], [1, 0, 0], [0, 0, 1]])),
            (cv2.ROTATE_90_COUNTERCLOCKWISE, np.array([[0, 1, 0], [-1, 0, width - 1], [0, 0, 1]])),
        )
        same_orientation = (width > height) == (ref_width > ref_height)
        orientations = straight + sideways if same_orientation else sideways + straight
        for rotation, rotate_scan in orientations:
            oriented = scan if rotation is None else cv2.rotate(scan, rotation)
            oriented_height, oriented_width = oriented.shape
            to_small = np.diag([small_width / oriented_width, small_height / oriented_height, 1])
            small = cv2.resize(oriented, self.size, interpolation=cv2.INTER_AREA)
            transform = self.find_small(small)
            if transform is not None:
                return small_to_ref @ transform @ to_small @ rotate_scan
        return None


def align(image: np.ndarray, transform: np.ndarray, form: Form) -> np.ndarray:
    height, width = form.reference.shape
    return cv2.warpPerspective(image, transform, (width, height), borderValue=255)


def ink(image: np.ndarray, baseline: np.ndarray | None) -> float:
    threshold = min(205, max(110, float(np.percentile(image, 80)) - 32))
    mask = image < threshold
    if baseline is not None:
        print_mask = cv2.dilate((baseline < 210).astype(np.uint8), np.ones((5, 5), np.uint8))
        mask &= print_mask == 0
    return float(mask.mean())


@dataclass(frozen=True)
class MarkScores:
    compact: float
    spanning: float
    compact_pixels: int
    stroke: bool


def mark_scores(image: np.ndarray, printed: np.ndarray | None, outline: np.ndarray | None,
                stroke_scale: float | None = None, *, contrast: int = 15) -> MarkScores:
    mask = ink_mask(image, contrast)
    if printed is not None:
        mask[printed != 0] = 0
    if outline is not None:
        interior = checkbox_mark_mask(mask, outline)
    else:
        # Ignore the outer edges of the region, where printed grid lines often intrude.
        height, width = mask.shape
        inset_x, inset_y = max(1, round(width * 0.05)), max(1, round(height * 0.05))
        interior = mask[inset_y:height - inset_y, inset_x:width - inset_x]
    _, labels, components, _ = cv2.connectedComponentsWithStats(interior, connectivity=8)
    minimum_area = max(3, round(interior.size * 0.00012))
    if stroke_scale is not None:
        minimum_area = max(minimum_area, 7, round(stroke_scale * 0.12))
    height, width = interior.shape
    tolerance = max(1, round(min(height, width) * 0.025))
    compact_area = spanning_area = 0
    stroke = False
    for component, bounds in enumerate(components[1:], 1):
        left, top, span_x, span_y, area = bounds
        if area < minimum_area:
            continue
        # A hard shadow or a printed rule can run across the entire response area.
        spans_width = left <= tolerance and left + span_x >= width - tolerance
        spans_height = top <= tolerance and top + span_y >= height - tolerance
        if spans_width or spans_height:
            spanning_area += int(area)
        else:
            compact_area += int(area)
            if stroke_scale is not None and not stroke:
                stroke = has_stroke_shape(labels, component, bounds, stroke_scale)
    return MarkScores(compact_area / interior.size, spanning_area / interior.size, compact_area, stroke)


def choice(field: Field, image: np.ndarray, baseline: np.ndarray | None,
           outlines: list[np.ndarray | None] | None = None, *, enhanced: bool = False) -> Answer:
    scores, faint_strokes = [], []
    page_scale = max(12, min(image.shape) * 0.05)
    for index, option in enumerate(field.options):
        crop = option.box.crop(image)
        outline = outlines[index] if outlines is not None else None
        printed = None
        if baseline is not None:
            printed = cv2.dilate(ink_mask(option.box.crop(baseline), 11), np.ones((5, 5), np.uint8))
        scale = None
        if enhanced:
            scale = min(cv2.boundingRect(outline)[2:]) if outline is not None else min(min(crop.shape), page_scale)
        score = mark_scores(crop, printed, outline, scale)
        scores.append(score)
        faint_strokes.append(
            enhanced and not score.stroke and score.compact < CLEAR_MARK_RATIO and score.spanning < POSSIBLE_MARK_RATIO
            and mark_scores(crop, printed, outline, scale, contrast=8).stroke
        )

    clear = tuple(index for index, score in enumerate(scores) if score.stroke or score.compact >= CLEAR_MARK_RATIO)
    possible = tuple(index for index, score in enumerate(scores)
                     if score.stroke or faint_strokes[index] or max(score.compact, score.spanning) >= POSSIBLE_MARK_RATIO)
    if any(score.spanning >= POSSIBLE_MARK_RATIO for score in scores):
        return Answer(picks=possible, pending=True, note="칸을 가로지르는 선이나 그림자가 있습니다. 원본을 확인하세요.")
    if enhanced and field.kind == "single" and len(clear) == 1:
        winner, = clear
        # A clear stroke can outrank small residual marks without dismissing a second plausible stroke.
        if scores[winner].stroke and all(
            not faint_strokes[index] and 3 * scores[index].compact_pixels < scores[winner].compact_pixels
            for index in possible if index != winner
        ):
            return Answer(picks=clear)
    if possible != clear or (field.kind == "single" and len(clear) > 1):
        return Answer(picks=possible, pending=True, note="흐린 표시 또는 중복 표시를 확인하세요.")
    return Answer(picks=clear)


def model_choice(field: Field, marks: list[Mark]) -> Answer:
    picks = tuple(index for index, mark in enumerate(marks) if mark == Mark.FILLED)
    if Mark.MISSING in marks:
        return Answer(picks=picks, pending=True, note="모델이 판독하지 못한 선택지 영역이 있습니다.")
    if Mark.UNCERTAIN in marks or (field.kind == "single" and len(picks) > 1):
        return Answer(picks=picks, pending=True, note="모델의 불확실한 표시 또는 중복 표시를 확인하세요.")
    return Answer(picks=picks)


def agree(omr: Answer, model: Answer) -> Answer:
    if omr.picks != model.picks:
        picks = tuple(sorted(set(omr.picks) | set(model.picks)))
        return Answer(picks=picks, pending=True, note=MODEL_DISAGREEMENT)
    if model.pending or omr.pending:
        return Answer(picks=omr.picks, pending=True, note=model.note or omr.note)
    return Answer(picks=omr.picks)


def text_answer(
    field: Field, image: np.ndarray, baseline: np.ndarray | None,
    writer: Handwriting | None, unavailable: str, stopping: Callable[[], bool],
) -> Answer:
    box = field.options[0].box
    region = box.crop(image)
    if ink(region, box.crop(baseline) if baseline is not None else None) < 0.001:
        return Answer(raw="")
    if writer is None:
        return Answer(pending=True, note=unavailable)
    try:
        raw = writer.transcribe(region)
    except HandwritingError as error:
        return Answer(pending=True, note=str(error))
    if stopping():
        return Answer(raw=raw, pending=True, note="작업이 중지되었습니다.")
    try:
        suggestion = writer.correct(raw)
    except HandwritingError as error:
        return Answer(raw=raw, pending=True, note=str(error))
    note = "손글씨 원본 및 교정 제안을 확인하세요." if raw else "필기가 있는지 원본을 확인하세요."
    return Answer(raw=raw, suggestion=suggestion or None, pending=True, note=note)


def process(
    form: Form, scans: list[Scan], issues: list[ScanIssue], use_ocr: bool,
    stopping: Callable[[], bool], progress: Callable[[str, int, int], None],
    writer: Handwriting | None = None,
    engine_config: EngineConfig | None = None,
) -> Report:
    form.validate()
    config = engine_config or EngineConfig()
    use_enhanced = config.engine == OPENCV and config.opencv_enhanced
    active_engine = OPENCV_ENHANCED if use_enhanced else config.engine
    report = Report(form, issues=list(issues), engine=active_engine, comparing=config.compare)
    registration = Alignment(form)
    baseline = form.reference if form.blank else None
    regions: list[Region] = []
    objective: dict[int, slice] = {}
    for index, item in enumerate(form.fields):
        if item.kind == "text":
            continue
        start = len(regions)
        outlines = checkbox_outlines([option.box.crop(form.reference) for option in item.options])
        regions.extend(Region(option.box, outline) for option, outline in zip(item.options, outlines))
        objective[index] = slice(start, len(regions))

    selected_model = config.hybrid_model if config.engine == HYBRID else config.engine
    opencv_variants = []
    if objective and (active_engine in (OPENCV, HYBRID) or config.compare):
        opencv_variants.append(OPENCV)
    if objective and use_enhanced:
        opencv_variants.append(OPENCV_ENHANCED)
    report.timings.update((key, EngineTiming()) for key in opencv_variants)
    models: dict[str, ModelEngine] = {}
    for key in MODEL_FILES if objective else ():
        if key != selected_model and not (config.compare and config.path_for(key).is_file()):
            continue
        try:
            models[key] = ModelEngine(key, config)
        except EngineError as error:
            if key == selected_model:
                raise ValueError(f"{ENGINE_NAMES[key]} · {error}") from error
            report.issues.append(ScanIssue(ENGINE_NAMES[key], str(error)))
        else:
            report.timings[key] = EngineTiming(models[key].device)
    failed_models = set()
    unavailable = "손글씨를 직접 입력하세요."
    if use_ocr and any(item.kind == "text" for item in form.fields):
        writer = writer or Handwriting()
        try:
            writer.check_model()
        except HandwritingError as error:
            unavailable, writer = str(error), None
    else:
        writer = None

    with closing(ScanReader()) as reader:
        for index, scan in enumerate(scans):
            if stopping():
                break
            progress(scan.title, index, len(scans))
            transform = None
            try:
                original = reader.read(scan)
                transform = registration.find(original, scan.camera)
                if transform is None:
                    issue = "양식에 맞춰 정렬할 수 없습니다. 원본을 보고 응답을 확인하세요."
                else:
                    image = align(original, transform, form)
                    predictions: dict[str, dict[int, Answer]] = {}
                    for key in opencv_variants:
                        if stopping():
                            break
                        started = perf_counter()
                        predictions[key] = {
                            pos: choice(form.fields[pos], image, baseline, [region.outline for region in regions[bounds]],
                                        enhanced=key == OPENCV_ENHANCED)
                            for pos, bounds in objective.items()
                        }
                        report.timings[key].seconds += perf_counter() - started
                        report.timings[key].pages += 1
                    for key, model in models.items():
                        if stopping():
                            break
                        started = perf_counter()
                        try:
                            marks = model.marks(image, regions, stopping)
                        except EngineError as error:
                            if key not in failed_models:
                                report.issues.append(ScanIssue(ENGINE_NAMES[key], str(error)))
                                failed_models.add(key)
                            marks = [Mark.MISSING] * len(regions)
                        predictions[key] = {pos: model_choice(form.fields[pos], marks[bounds])
                                            for pos, bounds in objective.items()}
                        timing = report.timings[key]
                        timing.device = model.device
                        timing.seconds += perf_counter() - started
                        timing.pages += 1
                    answers = []
                    for pos, item in enumerate(form.fields):
                        if stopping():
                            answers.extend(Answer(pending=True, note="작업이 중지되었습니다.")
                                           for _ in form.fields[len(answers):])
                            break
                        if item.kind == "text":
                            answers.append(text_answer(item, image, baseline, writer, unavailable, stopping))
                        elif config.engine == HYBRID:
                            answers.append(agree(predictions[OPENCV][pos], predictions[selected_model][pos]))
                        else:
                            answers.append(predictions[active_engine][pos])
                    snapshots = {key: {pos: (answer.picks, answer.pending) for pos, answer in values.items()}
                                 for key, values in predictions.items()} if config.compare else {}
                    report.pages.append(PageResult(scan, answers, transform, predictions=snapshots))
                    continue
            except (OSError, ValueError, RuntimeError, cv2.error) as error:
                issue = f"페이지 처리 실패 ({error})"
            report.pages.append(PageResult(
                scan, [Answer(pending=True, note=issue) for _ in form.fields], transform, issue,
            ))
    report.cancelled = stopping() or len(report.pages) < len(scans)
    return report


def comparison_rows(report: Report) -> list[list[str | int]]:
    rows = []
    for key, timing in report.timings.items():
        automatic = pending = disagreements = confirmed = correct = 0
        for page in report.pages:
            omr = page.predictions.get(OPENCV, {})
            for pos, (picks, review) in page.predictions.get(key, {}).items():
                pending += review
                automatic += not review
                if key != OPENCV and pos in omr:
                    disagreements += picks != omr[pos][0]
                answer = page.answers[pos]
                if answer.note == "수동 확인":
                    confirmed += 1
                    correct += not review and picks == answer.picks
        rows.append([ENGINE_NAMES[key], timing.device, timing.pages, automatic, pending,
                     "—" if key == OPENCV else disagreements,
                     f"{correct}/{confirmed} ({correct / confirmed:.1%})" if confirmed else "—",
                     f"{timing.seconds:.2f}"])
    return rows


def totals(report: Report, index: int) -> tuple[list[int], int, int, int]:
    counts = [0] * len(report.form.fields[index].options)
    valid = blank = pending = 0
    for page in report.pages:
        answer = page.answers[index]
        if answer.pending:
            pending += 1
        elif answer.picks or answer.final:
            valid += 1
            for pick in answer.picks:
                counts[pick] += 1
        else:
            blank += 1
    return counts, valid, blank, pending


def summary_sections(report: Report) -> list[tuple[list[str], list[list[str | int]]]]:
    choice_fields = [
        (index, question) for index, question in enumerate(report.form.fields) if question.kind != "text"
    ]
    sections = []
    for _, choices in groupby(choice_fields, key=lambda entry: frozenset(o.name for o in entry[1].options)):
        questions = list(choices)
        labels = [option.name for option in questions[0][1].options]
        rows = []
        for index, question in questions:
            counts, valid, blank, pending = totals(report, index)
            by_label = {option.name: count for option, count in zip(question.options, counts)}
            rows.append([question.name, *(by_label[label] for label in labels), valid, blank, pending])
        sections.append((["문항", *labels, *SUMMARY_STATUS_HEADERS], rows))
    return sections
