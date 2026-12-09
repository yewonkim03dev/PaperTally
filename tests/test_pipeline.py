from __future__ import annotations

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from openpyxl import load_workbook
from PIL import Image

from questionnaire.forms import Box, Field, Form, FormStore, Option
from questionnaire.recognition import process, totals
from questionnaire.scans import Scan, folder_scans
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
