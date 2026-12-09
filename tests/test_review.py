import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PIL import Image
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox

from questionnaire.forms import Box, Field, Form, Option
from questionnaire.quick_review import QuickReviewHelp
from questionnaire.recognition import MODEL_DISAGREEMENT, Answer, PageResult, Report
from questionnaire.review import Review
from questionnaire.review_store import ReviewStore
from questionnaire.scans import Scan


class ReviewTest(unittest.TestCase):
    def setUp(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        self.app = QApplication.instance() or QApplication([])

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

    def review_fixture(self, root: Path):
        reference = np.full((120, 150), 245, dtype=np.uint8)
        path = root / "response.png"
        Image.fromarray(reference).save(path)
        boxes = [Option("그렇다", Box(10, 10, 20, 20)), Option("보통이다", Box(45, 10, 20, 20))]
        fields = [Field("단일 선택", "single", boxes), Field("복수 선택", "multi", boxes),
                  Field("의견", "text", [Option("", Box(10, 80, 105, 30))])]
        form = Form("설문지", True, fields, reference)
        pages = [
            PageResult(Scan(path, 0, "첫 번째"), [Answer((0, 1), pending=True), Answer((0,)), Answer(pending=True)], np.eye(3)),
            PageResult(Scan(path, 0, "두 번째", camera=True),
                       [Answer((0,)), Answer((0,), pending=True, note=MODEL_DISAGREEMENT), Answer()], np.eye(3)),
        ]
        return Report(form, pages), path

    def show_quick(self, review: Review, report: Report):
        review.set_report(report)
        review.resize(950, 650)
        review.show()
        review.views.setCurrentIndex(review.quick_index)
        self.app.processEvents()
        return review.quick

    def test_quick_keys_prioritize_disagreement_and_support_undo_redo_and_text(self):
        with TemporaryDirectory() as directory:
            report, _ = self.review_fixture(Path(directory))
            review = Review()
            try:
                quick = self.show_quick(review, report)
                self.assertEqual(quick.position, (1, 1))
                self.assertEqual(quick.progress.text(), "0 / 3 완료")
                self.assertFalse(quick.preview.region.isEmpty())
                QTest.keyClick(quick, Qt.Key.Key_Space)
                self.assertTrue(quick.preview.region.isEmpty())
                QTest.keyClick(quick, Qt.Key.Key_1)
                self.assertEqual(quick.value((1, 1)), ())
                QTest.keyClick(quick, Qt.Key.Key_2)
                self.assertEqual(quick.value((1, 1)), (1,))
                QTest.keyClick(quick, Qt.Key.Key_Return)
                self.assertEqual(report.pages[1].answers[1].picks, (1,))
                self.assertEqual(quick.position, (0, 0))
                self.assertEqual(quick.progress.text(), "1 / 3 완료")
                QTest.keyClick(quick, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                self.assertTrue(report.pages[1].answers[1].pending)
                self.assertEqual(quick.position, (1, 1))
                QTest.keyClick(quick, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
                self.assertFalse(report.pages[1].answers[1].pending)
                self.assertEqual(quick.position, (0, 0))
                QTest.keyClick(quick, Qt.Key.Key_2)
                self.assertEqual(quick.value((0, 0)), (1,))
                QTest.keyClick(quick, Qt.Key.Key_0)
                self.assertEqual(quick.value((0, 0)), ())
                QTest.keyClick(quick, Qt.Key.Key_Tab, Qt.KeyboardModifier.ShiftModifier)
                self.assertEqual(quick.position, (0, 2))
                quick.text.setFocus()
                QTest.keyClicks(quick.text, "123")
                QTest.keyClick(quick.text, Qt.Key.Key_Return)
                QTest.keyClicks(quick.text, "abc")
                self.assertEqual(quick.text.toPlainText(), "123\nabc")
                self.assertTrue(report.pages[0].answers[2].pending)
                QTest.keyClick(quick.text, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual(report.pages[0].answers[2].final, "123\nabc")
                self.assertEqual(quick.position, (0, 0))
            finally:
                review.close()

    def test_quick_filter_skips_completed_questions_and_pages(self):
        with TemporaryDirectory() as directory:
            report, path = self.review_fixture(Path(directory))
            report.pages.insert(1, PageResult(Scan(path, 0, "완료"), [Answer(), Answer(), Answer()], np.eye(3)))
            review = Review()
            try:
                quick = self.show_quick(review, report)
                self.assertTrue(quick.only_pending.isChecked())
                self.assertEqual(quick.position, (2, 1))
                QTest.keyClick(quick, Qt.Key.Key_Left)
                self.assertEqual(quick.position, (0, 0))
                QTest.keyClick(quick, Qt.Key.Key_Down)
                self.assertEqual(quick.position, (0, 2))

                quick.only_pending.click()
                QTest.keyClick(quick, Qt.Key.Key_Up)
                self.assertEqual(quick.position, (0, 1))
                QTest.keyClick(quick, Qt.Key.Key_Return)
                self.assertEqual(quick.position, (0, 2))
                QTest.keyClick(quick, Qt.Key.Key_Right)
                self.assertEqual(quick.position, (1, 2))
                QTest.keyClick(quick, Qt.Key.Key_Tab)
                self.assertEqual(quick.position, (2, 1))

                quick.only_pending.click()
                review.commit_changes({(0, 0): Answer((0,)), (0, 2): Answer(), (2, 1): Answer((0,))})
                quick.activate()
                self.assertIsNone(quick.position)
                QTest.keyClick(quick, Qt.Key.Key_Left)
                self.assertIsNone(quick.position)
                quick.only_pending.click()
                self.assertEqual(quick.position, (0, 0))
            finally:
                review.close()

    def test_f1_opens_grouped_shortcut_help(self):
        with TemporaryDirectory() as directory:
            report, _ = self.review_fixture(Path(directory))
            review = Review()
            try:
                quick = self.show_quick(review, report)
                with patch.object(QuickReviewHelp, "exec") as show:
                    QTest.keyClick(quick, Qt.Key.Key_F1)
                    show.assert_called_once()
                    dialog = quick.findChild(QuickReviewHelp)
                    keycaps = [item.text() for item in dialog.findChildren(QLabel) if item.property("role") == "shortcut"]
                    self.assertIn("1–9", keycaps)
                    self.assertIn("Space", keycaps)
                    self.assertGreaterEqual(len(keycaps), 15)
            finally:
                review.close()

    def test_page_confirmation_requires_approval_and_skips_unresolved_single_choice(self):
        with TemporaryDirectory() as directory:
            report, _ = self.review_fixture(Path(directory))
            review = Review()
            try:
                quick = self.show_quick(review, report)
                QTest.keyClick(quick, Qt.Key.Key_Left)
                QTest.keyClick(quick, Qt.Key.Key_Down)
                self.assertEqual(quick.position, (0, 2))
                self.assertEqual(sum(answer.pending for answer in report.pages[0].answers), 2)
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Cancel.value) as confirm:
                    QTest.keyClick(quick, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
                    confirm.assert_called_once()
                self.assertEqual(sum(answer.pending for answer in report.pages[0].answers), 2)
                with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes.value):
                    QTest.keyClick(quick, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
                self.assertTrue(report.pages[0].answers[0].pending)
                self.assertFalse(report.pages[0].answers[2].pending)
                self.assertTrue(report.pages[1].answers[1].pending)
            finally:
                review.close()

    def test_resume_restores_confirmations_draft_zoom_and_camera_image(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            report, path = self.review_fixture(root)
            store = ReviewStore(root / "review.sqlite3")
            review = Review(store)
            try:
                quick = self.show_quick(review, report)
                QTest.keyClick(quick, Qt.Key.Key_2)
                QTest.keyClick(quick, Qt.Key.Key_Return)
                QTest.keyClick(quick, Qt.Key.Key_2)
                quick.preview.factor = 1.5
                QTest.keyClick(quick, Qt.Key.Key_Space)
                review.save_quick_position()
            finally:
                review.close()
            path.unlink()
            resumed = Review(store)
            try:
                resumed.show()
                resumed.resume.click()
                self.assertEqual(resumed.views.currentIndex(), resumed.quick_index)
                self.assertEqual(resumed.quick.progress.text(), "1 / 3 완료")
                self.assertEqual(resumed.quick.position, (0, 0))
                self.assertEqual(resumed.quick.value((0, 0)), (1,))
                self.assertFalse(resumed.quick.zoomed)
                self.assertEqual(resumed.quick.preview.factor, 1.5)
                self.assertEqual(resumed.report.pages[1].answers[1].picks, (0, 1))
                np.testing.assert_array_equal(resumed.source_image(1), report.form.reference)
            finally:
                resumed.close()
