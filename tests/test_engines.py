from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np
from openpyxl import load_workbook
from PIL import Image

from questionnaire.engines import ENGINE_NAMES, OPENCV, OPENCV_ENHANCED, EngineConfig, Mark, ModelEngine, Region
from questionnaire.forms import Box, Field, Form, Option
from questionnaire.recognition import Answer, PageResult, Report, comparison_rows, process
from questionnaire.scans import Scan, file_scans
from questionnaire.workbook import export


def survey():
    image = np.full((430, 360), 255, np.uint8)
    for index in range(6):
        cv2.putText(image, f"Survey option {index}", (28, 45 + index * 46),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, 15, 2)
    regions = [Box(32, 340, 54, 55), Box(135, 340, 54, 55)]
    for box in regions:
        cv2.rectangle(image, (box.x + 14, box.y + 13), (box.x + 34, box.y + 33), 20, 2)
    choices = [Option("예", regions[0]), Option("아니오", regions[1])]
    return Form("설문지", True, [Field("문항 1", "single", choices)], image)


class EngineTest(TestCase):
    def test_missing_and_disagreement_are_reviewed_and_comparison_uses_confirmed_response(self):
        form = survey()
        with TemporaryDirectory() as directory:
            file = Path(directory) / "빈 설문지.png"
            Image.fromarray(form.reference).save(file)
            scans = file_scans(file)
            for marks, note in (([Mark.MISSING, Mark.EMPTY], "판독하지 못한"),
                                ([Mark.FILLED, Mark.EMPTY], "자동 판독이 다릅니다")):
                with self.subTest(marks=marks), patch("questionnaire.recognition.ModelEngine") as engine:
                    engine.return_value.marks.return_value = marks
                    engine.return_value.device = "CPU"
                    report = process(form, scans, [], False, lambda: False, lambda *_: None,
                                     engine_config=EngineConfig("hybrid", "cpu", "efficientnet", True, opencv_enhanced=True))
                    self.assertNotIn(OPENCV_ENHANCED, report.timings)
                    answer = report.pages[0].answers[0]
                    self.assertTrue(answer.pending)
                    self.assertIn(note, answer.note)
                    answer.picks, answer.pending, answer.note = (), False, "수동 확인"
                    self.assertEqual(comparison_rows(report)[0][6], "1/1 (100.0%)")
                    self.assertEqual(comparison_rows(report)[1][6], "0/1 (0.0%)")

    def test_enhanced_opencv_is_opt_in_and_compares_both_passes_on_one_scan(self):
        reference = np.pad(survey().reference, ((0, 100), (0, 260)), constant_values=255)
        boxes = [Box(x, 405, 265, 116) for x in (14, 316)]
        field = Field("문항", "single", [Option(str(index), box) for index, box in enumerate(boxes)])
        form = Form("설문지", True, [field], reference)
        marked = reference.copy()
        cv2.polylines(marked, [np.int32([(437, 466), (444, 473), (455, 457)])], False, 80, 1, cv2.LINE_AA)
        with TemporaryDirectory() as directory:
            scan = Path(directory) / "넓은 응답 칸.png"
            Image.fromarray(marked).save(scan)
            scans = file_scans(scan)
            with patch.object(EngineConfig, "path_for", return_value=scan.with_suffix(".onnx")):
                classic = process(form, scans, [], False, lambda: False, lambda *_: None)
                enhanced = process(form, scans, [], False, lambda: False, lambda *_: None,
                                   engine_config=EngineConfig(compare=True, opencv_enhanced=True))
            self.assertEqual(classic.engine, OPENCV)
            self.assertEqual(classic.pages[0].answers[0], Answer())
            self.assertEqual(enhanced.engine, OPENCV_ENHANCED)
            self.assertEqual(enhanced.pages[0].answers[0], Answer((1,)))
            self.assertEqual(enhanced.pages[0].predictions[OPENCV][0], ((), False))
            self.assertEqual(enhanced.pages[0].predictions[OPENCV_ENHANCED][0], ((1,), False))
            self.assertEqual([row[0] for row in comparison_rows(enhanced)], [ENGINE_NAMES[OPENCV],
                                                                           ENGINE_NAMES[OPENCV_ENHANCED]])

    def test_bundled_classifier_runs_on_cpu_without_importing_pytorch(self):
        form = survey()
        region = Region(form.fields[0].options[0].box, np.int32([(14, 13), (34, 13), (34, 33), (14, 33)]))
        engine = ModelEngine("efficientnet", EngineConfig(device="cpu"))
        result = engine.marks(form.reference, [region, Region(region.box, None)], lambda: False)
        self.assertEqual(engine.device, "CPU")
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1], Mark.MISSING)

    def test_detail_export_continues_on_another_sheet_at_the_row_limit(self):
        form = survey()
        report = Report(form, [PageResult(Scan(Path(f"page-{i}.png"), 0, f"page-{i}"), [Answer((0,))])
                               for i in range(8)])
        with TemporaryDirectory() as directory, patch("questionnaire.workbook.EXCEL_MAX_ROWS", 4):
            output = Path(directory) / "집계.xlsx"
            export(output, report)
            workbook = load_workbook(output)
            try:
                detail = [workbook[name] for name in workbook.sheetnames if name.startswith("페이지별 응답")]
                self.assertEqual([sheet.max_row for sheet in detail], [4, 4, 3])
                self.assertEqual([row[0] for sheet in detail for row in sheet.iter_rows(min_row=2, values_only=True)],
                                 [f"page-{i}" for i in range(8)])
            finally:
                workbook.close()
