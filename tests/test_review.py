import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from questionnaire.forms import Box, Field, Form, Option
from questionnaire.recognition import Answer, PageResult, Report
from questionnaire.review import Review
from questionnaire.scans import Scan


class ReviewTest(unittest.TestCase):
    def test_single_choice_replaces_checks_and_multi_choice_keeps_them(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            path = Path(directory) / "response.png"
            reference = np.full((100, 120), 255, dtype=np.uint8)
            Image.fromarray(reference).save(path)
            options = [Option(name, Box(8 + pos * 30, 10, 22, 22))
                       for pos, name in enumerate(["그렇다", "보통이다", "그렇지 않다"])]
            form = Form("설문지", True, [Field("단일 선택", "single", options),
                                      Field("복수 선택", "multi", options)], reference)
            single, multi = Answer((0, 1), pending=True), Answer((0,))
            report = Report(form, [PageResult(Scan(path, 0, path.name), [single, multi], np.eye(3))])
            review = Review()
            try:
                review.set_report(report)
                review.only_pending.setChecked(False)
                self.assertEqual(review.checked_options(), (0, 1))
                review.options.item(1).setCheckState(Qt.CheckState.Unchecked)
                self.assertEqual(review.checked_options(), (1,))
                review.options.item(2).setCheckState(Qt.CheckState.Checked)
                self.assertEqual(review.checked_options(), (2,))
                self.assertEqual(single.picks, (0, 1))
                review.options.item(0).setCheckState(Qt.CheckState.Checked)
                self.assertEqual(review.checked_options(), (0,))

                review.options.item(1).setCheckState(Qt.CheckState.Checked)
                review.confirm.click()
                self.assertEqual(single.picks, (1,))
                self.assertFalse(single.pending)
                review.options.item(1).setCheckState(Qt.CheckState.Unchecked)
                self.assertEqual(review.checked_options(), ())

                review.field.setCurrentIndex(1)
                review.options.item(2).setCheckState(Qt.CheckState.Checked)
                self.assertEqual(review.checked_options(), (0, 2))
                review.confirm.click()
                self.assertEqual(multi.picks, (0, 2))
                app.processEvents()
            finally:
                review.close()
