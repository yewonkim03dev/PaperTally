from __future__ import annotations

import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from openpyxl import load_workbook
from PIL import Image

from questionnaire.engines import EngineConfig
from questionnaire.forms import Box, Field, Form, FormStore, Option
from questionnaire.recognition import Answer, PageResult, Report, choice, process, summary_sections, totals
from questionnaire.scans import Scan, file_scans, folder_scans, read_scan
from questionnaire.workbook import export


def sample():
    image = np.full((900, 640), 255, dtype=np.uint8)
    for line in range(14):
        y = 65 + line * 56
        cv2.putText(image, f"{line + 10}. QUESTIONNAIRE SAMPLE {line * 71}", (40, y),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.64, 25, 2, cv2.LINE_AA)
        cv2.putText(image, f"REF-{92 - line}", (496, y), cv2.FONT_HERSHEY_SIMPLEX, 0.59, 30, 2)
    return image


def skew(image):
    mapping = cv2.getRotationMatrix2D((320, 450), 2.2, 1.025)
    mapping[:, 2] += [11, -8]
    return cv2.warpAffine(image, mapping, (640, 900), borderValue=255)


def mark(image, box, tone=45):
    x, y = box.x, box.y
    cv2.line(image, (x + 4, y + 14), (x + 9, y + 21), tone, 3)
    cv2.line(image, (x + 9, y + 21), (x + 22, y + 6), tone, 3)


class SampleOCR:
    def check_model(self):
        pass

    def transcribe(self, crop):
        return "친절햇어요"

    def correct(self, text):
        return text.replace("햇", "했")


class PipelineTest(unittest.TestCase):
    def test_wide_checkbox_regions_exclude_print_from_a_filled_reference(self):
        original = sample()
        original[325:438] = 242
        boxes = [Box(index * 200 + 28, 330, 140, 100) for index in range(3)]
        for index, region in enumerate(boxes):
            x, y = region.x + 38 + index * 2, 370 - index * 2
            cv2.rectangle(original, (x, y), (x + 23, y + 23), 35, 2)
            cv2.putText(original, f"Option {index + 1}", (x + 31, y + 17),
                        cv2.FONT_HERSHEY_SIMPLEX, .62, 45, 1, cv2.LINE_AA)

        def with_mark(index):
            page = original.copy()
            x, y = boxes[index].x + 38 + index * 2, 370 - index * 2
            points = np.int32([(x - 8, y + 3), (x + 8, y + 17), (x + 29, y - 16)])
            cv2.polylines(page, [points], False, 52, 3, cv2.LINE_AA)
            return page

        field = Field("만족도", "single", [Option(str(i + 1), box) for i, box in enumerate(boxes)])
        form = Form("작성된 기준", False, [field], with_mark(0))
        with TemporaryDirectory() as directory:
            root = Path(directory)
            circled = original.copy()
            box = boxes[1]
            cv2.circle(circled, (box.x + 52, 380), 23, 40, 2, cv2.LINE_AA)
            for index, page in enumerate((with_mark(0), with_mark(2), original, circled)):
                Image.fromarray(page).save(root / f"{index}.png")
            scans, issues = folder_scans(root, lambda: False)
            report = process(form, scans, issues, False, lambda: False, lambda *_: None)
            self.assertEqual([page.answers[0].picks for page in report.pages], [(0,), (2,), (), (1,)])
            self.assertFalse(any(page.pending for page in report.pages))
            enhanced = process(form, scans, issues, False, lambda: False, lambda *_: None,
                               engine_config=EngineConfig(opencv_enhanced=True))
            self.assertEqual([page.answers for page in enhanced.pages], [page.answers for page in report.pages])

    def test_usb_metadata_is_ignored_and_nested_scan_is_read(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            system_folder = root / "System Volume Information"
            system_folder.mkdir()
            fake_dib_header = struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 53542, 0, 0, 0, 0, 0, 0)
            (system_folder / "WPSettings.dat").write_bytes(fake_dib_header)
            (root / "unknown.dat").write_bytes(fake_dib_header)
            Image.fromarray(sample()).save(system_folder / "설문.pdf")
            Image.fromarray(sample()).save(root / "설문.dib")
            recycle_bin = root / "$RECYCLE.BIN"
            recycle_bin.mkdir()
            Image.fromarray(sample()).save(recycle_bin / "deleted.pdf")
            (root / "broken.bmp").write_bytes(b"invalid bitmap")

            scans, issues = folder_scans(root, lambda: False)
            self.assertEqual([scan.format for scan in scans], ["DIB", "PDF"])
            self.assertEqual([scan.path.name for scan in scans], ["설문.dib", "설문.pdf"])
            self.assertEqual([issue.label for issue in issues], ["broken.bmp"])
            for scan in scans:
                self.assertGreater(read_scan(scan).size, 0)

    def test_mixed_pdf_page_orientations_match_an_upright_template(self):
        reference = sample()
        yes, no = Box(120, 350, 28, 31), Box(190, 350, 28, 31)
        form = Form("양식", True, [Field("만족도", "single", [Option("예", yes), Option("아니요", no)])], reference)
        marked = reference.copy()
        mark(marked, no)
        pages = [Image.fromarray(marked)]
        pages.extend(Image.fromarray(cv2.rotate(marked, direction))
                     for direction in (cv2.ROTATE_180, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_90_COUNTERCLOCKWISE))
        with TemporaryDirectory() as temp:
            path = Path(temp) / "방향이 섞인 설문.pdf"
            pages[0].save(path, save_all=True, append_images=pages[1:])
            scans = file_scans(path)
            report = process(form, scans, [], False, lambda: False, lambda *_: None)
            self.assertEqual(len(report.pages), 4)
            self.assertEqual(totals(report, 0), ([0, 4], 4, 0, 0))

    def test_copy_labels_to_existing_and_new_questions(self):
        first = Box(120, 350, 28, 31)
        second = Box(190, 350, 28, 31)
        named = [Option("그렇다", first), Option("보통이다", second), Option("그렇지 않다", first)]
        existing = Field("문항 2", "single", [Option(f"선택지 {i + 1}", box)
                                            for i, box in enumerate((second, first, second))])
        comment = Field("건의", "text", [Option("손글씨", first)])
        demographics = Field("연령대", "single", [Option(str(age), first) for age in (50, 60, 70, 80)])
        fields = [Field("문항 1", "single", named), existing, comment, demographics]
        form = Form("설문", True, fields, sample())

        self.assertEqual(form.copy_choice_names(0, 1, 5), (3, 2))
        names = [option.name for option in named]
        self.assertEqual([option.name for option in existing.options], names)
        self.assertEqual([option.box for option in existing.options], [second, first, second])
        self.assertEqual(comment.options, [Option("손글씨", first)])
        self.assertEqual(len(demographics.options), 4)
        self.assertEqual([field.name for field in form.fields[4:]], ["문항 5", "문항 6"])
        self.assertEqual([option.name for option in form.fields[4].options], names)
        self.assertTrue(all(option.box is None for option in form.fields[4].options))
        with self.assertRaisesRegex(ValueError, "문항 5.*응답 영역"):
            form.validate()
        for question in form.fields[4:]:
            for option in question.options:
                option.box = second
        with TemporaryDirectory() as temp:
            store = FormStore(Path(temp) / "forms.sqlite3")
            loaded = store.get(store.save(form))
            self.assertEqual(loaded.fields[5].options, [Option(name, second) for name in names])

    def test_thin_marks_are_read_under_uneven_lighting(self):
        choices = [Option(name, Box(index * 270, 0, 270, 116))
                   for index, name in enumerate(("그렇다", "보통이다", "그렇지 않다"))]
        field = Field("문항", "single", choices)
        light = np.interp(np.arange(810), [0, 270, 400, 540, 809], [155, 119, 122, 180, 190])
        blank = np.tile(light.astype(np.uint8), (116, 1))
        with_ring = blank.copy()
        cv2.circle(with_ring, (115, 59), 22, 42, 3, cv2.LINE_AA)
        answer = choice(field, with_ring, None)
        self.assertEqual(answer.picks, (0,))
        self.assertFalse(answer.pending)
        self.assertEqual(choice(field, blank, None), Answer())

        with_fill = blank.copy()
        cv2.circle(with_fill, (411, 59), 37, 32, -1)
        answer = choice(field, with_fill, None)
        self.assertEqual(answer.picks, (1,))
        self.assertFalse(answer.pending)

    def test_enhanced_detects_low_coverage_strokes_and_reviews_ambiguous_marks(self):
        width, height = 270, 116
        boxes = [Box(index * width, 0, width, height) for index in range(3)]
        field = Field("문항", "single", [Option(str(index), box) for index, box in enumerate(boxes)])
        blank = np.full((height, 3 * width), 235, np.uint8)
        check = np.int32([(126, 58), (133, 64), (144, 49)])
        clean = blank.copy()
        cv2.polylines(clean, [check], False, 80, 1, cv2.LINE_AA)
        self.assertEqual(choice(field, clean, None), Answer())
        self.assertEqual(choice(field, clean, None, enhanced=True), Answer(picks=(0,)))

        circled = blank.copy()
        cv2.circle(circled, (384, 52), 7, 80, 1, cv2.LINE_AA)
        self.assertEqual(choice(field, circled, None, enhanced=True), Answer(picks=(1,)))

        faint = blank.copy()
        cv2.polylines(faint, [check], False, 222, 1, cv2.LINE_AA)
        self.assertEqual(choice(field, faint, None), Answer())
        self.assertEqual((answer := choice(field, faint, None, enhanced=True)).picks, (0,))
        self.assertTrue(answer.pending)

        doubled = clean.copy()
        cv2.polylines(doubled, [check + np.int32([width, 0])], False, 118, 1, cv2.LINE_AA)
        self.assertEqual((answer := choice(field, doubled, None, enhanced=True)).picks, (0, 1))
        self.assertTrue(answer.pending)
        self.assertEqual(choice(Field("복수", "multi", field.options), doubled, None, enhanced=True), Answer((0, 1)))

        for x in (350, 365, 380):
            cv2.circle(blank, (x, 64), 1, 80, -1)
        self.assertEqual(choice(field, blank, None, enhanced=True), Answer())

    def test_enhanced_single_choice_can_discard_small_fragments_with_a_clear_stroke(self):
        boxes = [Box(index * 110, 0, 110, 70) for index in range(2)]
        field = Field("문항", "single", [Option(str(index), box) for index, box in enumerate(boxes)])
        image = np.full((70, 220), 235, np.uint8)
        for x in (147, 173):
            cv2.circle(image, (x, 35), 2, 80, -1)
        self.assertTrue(choice(field, image, None, enhanced=True).pending)
        cv2.polylines(image, [np.int32([(42, 35), (53, 44), (71, 23)])], False, 80, 3, cv2.LINE_AA)
        self.assertTrue(choice(field, image, None).pending)
        self.assertEqual(choice(field, image, None, enhanced=True), Answer((0,)))

    def test_marks_across_cell_sizes_and_lighting(self):
        for width, height in ((26, 24), (82, 64), (270, 115), (128, 200)):
            columns = [Box(width * index, 0, width, height) for index in range(3)]
            field = Field("문항", "single", [Option(str(index), box) for index, box in enumerate(columns)])
            y, x = np.mgrid[:height, :width]
            flat = 190 + 18 * x / width + 6 * y / height
            gradient = flat - 85 * np.exp(-((x / width - .45) ** 2 + (y / height - .55) ** 2) / .22)
            penumbra = flat - 70 * np.clip((x / width - .23 - .31 * y / height) / .17, 0, 1)
            center = width // 2, height // 2
            radius = max(3, round(min(width, height) * .18))
            stroke = max(1, round(min(width, height) * .029))
            for lighting in (flat, gradient, penumbra):
                blank = np.tile(lighting.astype(np.uint8), (1, 3))
                self.assertEqual(choice(field, blank, None), Answer())
                self.assertEqual(choice(field, blank, None, enhanced=True), Answer())
                for index, shape in enumerate(("ring", "check", "cross", "filled")):
                    with self.subTest(size=(width, height), shape=shape, lighting=lighting[0, 0]):
                        image = blank.copy()
                        selected = index % 3
                        cell = columns[selected].crop(image)
                        tone = int(cell[center[1], center[0]]) - 65
                        x0, y0 = center
                        if shape in ("ring", "filled"):
                            thickness = -1 if shape == "filled" else stroke
                            cv2.circle(cell, center, radius, tone, thickness, cv2.LINE_AA)
                        elif shape == "check":
                            points = np.int32([(x0 - radius, y0), (x0 - radius // 3, y0 + radius // 2),
                                               (x0 + radius, y0 - radius)])
                            cv2.polylines(cell, [points], False, tone, stroke, cv2.LINE_AA)
                        else:
                            cv2.line(cell, (x0 - radius, y0 - radius), (x0 + radius, y0 + radius),
                                     tone, stroke, cv2.LINE_AA)
                            cv2.line(cell, (x0 + radius, y0 - radius), (x0 - radius, y0 + radius),
                                     tone, stroke, cv2.LINE_AA)
                        self.assertEqual(choice(field, image, None), Answer(picks=(selected,)))
                        self.assertEqual(choice(field, image, None, enhanced=True), Answer(picks=(selected,)))

            shadowed = np.tile(flat.astype(np.uint8), (1, 3))
            columns[1].crop(shadowed)[x / width > .34 + .31 * y / height] -= 70
            shadow_answer = choice(field, shadowed, None)
            self.assertTrue(shadow_answer.pending)
            self.assertIn("그림자", shadow_answer.note)
            self.assertEqual(choice(field, shadowed, None, enhanced=True), shadow_answer)

    def test_summary_groups_matching_choice_names_and_separates_other_questions(self):
        box = Box(120, 350, 28, 31)
        fields = [
            Field("1", "single", [Option("그렇다", box), Option("보통이다", box)]),
            Field("2", "multi", [Option("보통이다", box), Option("그렇다", box)]),
            Field("성별", "single", [Option("남성", box), Option("여성", box)]),
        ]
        form = Form("설문", False, fields, sample())
        scan = Scan(Path("test.png"), 0, "test.png")
        report = Report(form, [
            PageResult(scan, [Answer(picks=(0,)), Answer(picks=(0, 1)), Answer(picks=(1,))]),
            PageResult(scan, [Answer(picks=(1,), pending=True), Answer(), Answer(picks=(0,))]),
        ])
        status = ["유효 응답", "무응답", "검토 필요"]
        sections = summary_sections(report)
        self.assertEqual(sections, [
            (["문항", "그렇다", "보통이다", *status], [["1", 1, 0, 1, 0, 1], ["2", 1, 1, 1, 1, 0]]),
            (["문항", "남성", "여성", *status], [["성별", 1, 1, 2, 0, 0]]),
        ])
        with TemporaryDirectory() as temp:
            output = Path(temp) / "선택지 유형별.xlsx"
            export(output, report)
            book = load_workbook(output)
            try:
                self.assertEqual(book.active["B1"].value, "그렇다")
                self.assertIsNone(book.active["B4"].value)
                self.assertEqual(book.active["B5"].value, "남성")
                self.assertEqual(book.active["C6"].value, 1)
            finally:
                book.close()

    def test_heic_and_mixed_scan_formats_are_detected_from_contents(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            reference = sample()
            first, second = Box(120, 350, 28, 31), Box(190, 350, 28, 31)
            fields = [Field("만족도", "single", [Option("예", first), Option("아니요", second)])]
            base_path = root / "기준.HEIC"
            Image.fromarray(reference).convert("RGB").save(base_path, format="HEIF", quality=96)
            base, = file_scans(base_path)
            self.assertEqual(base.format, "HEIF")
            form = Form("설문", True, fields, read_scan(base))

            usb = root / "USB"
            usb.mkdir()
            marked = reference.copy()
            mark(marked, second)
            image = Image.fromarray(marked).convert("RGB")
            for name, kind in [("01.HEIC", "HEIF"), ("02", "PNG"), ("03.JPG", "AVIF"), ("04.jp2", "JPEG2000")]:
                image.save(usb / name, format=kind)
            blank = Image.fromarray(reference).convert("RGB")
            image.copy().save(usb / "05.img", format="PDF", save_all=True, append_images=[blank.copy()])
            image.copy().save(usb / "06.tiff", format="TIFF", save_all=True, append_images=[blank.copy()])
            image.copy().save(usb / "07.gif", format="GIF", save_all=True, append_images=[blank.copy()])
            (usb / "08.HEIC").write_bytes(b"corrupt")
            (usb / "09.txt").write_text("ignore")

            scans, issues = folder_scans(usb, lambda: False)
            self.assertEqual([scan.format for scan in scans],
                             ["HEIF", "PNG", "AVIF", "JPEG2000", "PDF", "PDF", "TIFF", "TIFF", "GIF"])
            self.assertEqual([issue.label for issue in issues], ["08.HEIC"])
            self.assertEqual(scans[5].title, "05.img · 2쪽")
            report = process(form, scans, issues, False, lambda: False, lambda *_: None)
            self.assertEqual(totals(report, 0), ([0, 7], 7, 2, 0))

    def test_usb_mixed_files_filled_reference_review_and_export(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            usb = root / "설문 USB"
            batch = usb / "하위 폴더"
            batch.mkdir(parents=True)
            first = Box(120, 350, 28, 31)
            second = Box(190, 350, 28, 31)
            handwriting = Box(103, 569, 288, 32)
            form_fields = [Field("=객관식", "single", [Option("예", first), Option("아니요", second)]),
                           Field("건의", "text", [Option("손글씨", handwriting)])]
            reference = sample()
            filled = reference.copy()
            mark(filled, first)
            store = FormStore(root / "settings" / "forms.sqlite3")
            key = store.save(Form("만족도", False, form_fields, filled))
            form = store.get(key)
            self.assertFalse(form.blank)

            single = reference.copy()
            mark(single, second)
            cv2.line(single, (120, 584), (193, 589), 40, 3)
            Image.fromarray(skew(single)).save(batch / "01.png")

            double = reference.copy()
            mark(double, first)
            mark(double, second)
            Image.fromarray(skew(double)).save(
                batch / "02.pdf", save_all=True, append_images=[Image.fromarray(reference)]
            )
            (batch / "손상.png").write_bytes(b"invalid")
            (usb / "ignored.txt").write_text("ignored")
            Image.fromarray(np.full_like(reference, 255)).save(batch / "03.png")

            scans, issues = folder_scans(usb, lambda: False)
            self.assertEqual(len(scans), 4)
            self.assertEqual(len(issues), 1)
            report = process(form, scans, issues, True, lambda: False, lambda *_: None, SampleOCR())
            first_page, double_page, blank_page, unrelated_page = report.pages
            self.assertEqual(first_page.answers[0].picks, (1,))
            self.assertFalse(first_page.answers[0].pending)
            self.assertEqual(double_page.answers[0].picks, (0, 1))
            self.assertTrue(double_page.answers[0].pending)
            self.assertEqual(blank_page.answers[0].picks, ())
            self.assertFalse(blank_page.answers[0].pending)
            self.assertTrue(unrelated_page.pending)
            self.assertIsNone(unrelated_page.transform)
            self.assertEqual(totals(report, 0), ([0, 1], 1, 1, 2))

            text = first_page.answers[1]
            self.assertEqual((text.raw, text.suggestion, text.pending), ("친절햇어요", "친절했어요", True))
            text.final, text.pending = text.suggestion, False
            output = root / "집계.xlsx"
            export(output, report)
            workbook = load_workbook(output)
            try:
                self.assertEqual(workbook.active.title, "객관식 요약")
                self.assertEqual([cell.value for cell in workbook.active[2]], ["=객관식", 0, 1, 1, 1, 2])
                self.assertEqual(workbook.active["A2"].data_type, "s")
                self.assertEqual(workbook.active["D1"].border.left.style, "medium")
                self.assertEqual(workbook.active["D2"].border.left.style, "medium")
                self.assertEqual(workbook["객관식 집계"]["B2"].data_type, "s")
                self.assertEqual(workbook["객관식 집계"]["D3"].value, 1)
                result = workbook["페이지별 응답"]
                self.assertEqual([result[f"{column}6"].value for column in "EFG"],
                                 ["친절했어요", "친절햇어요", "친절했어요"])
                self.assertEqual(workbook["처리 상태"].max_row, 3)
            finally:
                workbook.close()

    def test_webcam_removes_background_and_rectifies_perspective(self):
        image = sample()
        first, second = Box(120, 350, 28, 31), Box(190, 350, 28, 31)
        fields = [Field("만족도", "single", [Option("예", first), Option("아니오", second)])]
        form = Form("카메라 테스트", True, fields, image)
        written = image.copy()
        mark(written, second)
        source = np.float32([[0, 0], [639, 0], [639, 899], [0, 899]])
        destination = np.float32([[356, 47], [897, 76], [925, 789], [284, 761]])
        transform = cv2.getPerspectiveTransform(source, destination)
        scene = cv2.warpPerspective(written, transform, (1280, 850), borderValue=70)
        with TemporaryDirectory() as temp:
            path = Path(temp) / "촬영.jpg"
            Image.fromarray(scene).save(path, quality=93)
            report = process(form, [Scan(path, 0, "웹캠", camera=True)], [], False,
                             lambda: False, lambda *_: None)
            self.assertEqual(totals(report, 0), ([0, 1], 1, 0, 0))

    def test_cancellation_keeps_completed_pages(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp)
            png = Image.fromarray(sample())
            png.save(folder / "01.png")
            png.save(folder / "02.png")
            scans, issues = folder_scans(folder, lambda: False)
            form = Form("양식", True, [Field("문항", "single", [Option("예", Box(120, 350, 28, 31))])],
                        sample())
            ticks = 0

            def stop():
                return ticks >= 1

            def progress(*_):
                nonlocal ticks
                ticks += 1

            report = process(form, scans, issues, False, stop, progress)
            self.assertTrue(report.cancelled)
            self.assertEqual(len(report.pages), 1)
            self.assertTrue(report.pages[0].pending)


if __name__ == "__main__":
    unittest.main()
