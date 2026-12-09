import ctypes
import os
import sys
import unittest
from ctypes import wintypes
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QLineEdit, QMainWindow, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget,
)

from main import STYLE
from questionnaire.engines import HYBRID, OPENCV, OPENCV_ENHANCED
from questionnaire.forms import Box, Field, Form, FormStore, Option
from questionnaire.theme import TEXT_COLOR, WINDOW_COLOR, apply_light_theme
from questionnaire.window import MainWindow


class ThemeTest(unittest.TestCase):
    def test_opencv_enhanced_setting_is_opt_in_and_only_editable_for_opencv(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            settings = QSettings(str(folder / "settings.ini"), QSettings.Format.IniFormat)
            with patch("questionnaire.window.QSettings", return_value=settings):
                window = MainWindow(FormStore(folder / "forms.sqlite3"))
            try:
                def edit_dialog(dialog):
                    engine = next(combo for combo in dialog.findChildren(QComboBox) if combo.findData(OPENCV) >= 0)
                    enhanced = next(box for box in dialog.findChildren(QCheckBox) if box.text() == "OpenCV 개선판 사용")
                    self.assertEqual(engine.findData(OPENCV_ENHANCED), -1)
                    self.assertTrue(enhanced.isEnabled())
                    self.assertFalse(enhanced.isChecked())
                    engine.setCurrentIndex(engine.findData(HYBRID))
                    self.assertFalse(enhanced.isEnabled())
                    engine.setCurrentIndex(engine.findData(OPENCV))
                    self.assertTrue(enhanced.isEnabled())
                    enhanced.click()
                    return QDialog.DialogCode.Accepted

                with patch.object(QDialog, "exec", edit_dialog):
                    window.configure_engine()
                self.assertTrue(window.engine_config().opencv_enhanced)
                settings.sync()
                self.assertTrue(QSettings(settings.fileName(), QSettings.Format.IniFormat)
                                .value("opencv_enhanced", False, bool))
            finally:
                window.close()
                app.processEvents()

    def test_form_selection_survives_reopening_with_the_same_database(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as directory:
            folder = Path(directory)
            settings_path = str(folder / "settings.ini")
            store = FormStore(folder / "forms.sqlite3")
            reference = np.full((80, 80), 255, dtype=np.uint8)
            field = Field("문항 1", "single", [Option("예", Box(5, 5, 20, 20))])
            first = store.save(Form("첫 번째 양식", True, [field], reference))
            second = store.save(Form("두 번째 양식", True, [field], reference))
            settings = QSettings(settings_path, QSettings.Format.IniFormat)
            with patch("questionnaire.window.QSettings", return_value=settings):
                first_window = MainWindow(store)
            self.assertEqual(first_window.forms.currentData(), second)
            first_window.forms.setCurrentIndex(first_window.forms.findData(first))
            first_window.close()
            settings.sync()

            restored = QSettings(settings_path, QSettings.Format.IniFormat)
            with patch("questionnaire.window.QSettings", return_value=restored):
                reopened = MainWindow(store)
            try:
                app.processEvents()
                self.assertEqual(reopened.forms.currentData(), first)
                self.assertIsNotNone(reopened.selected_form())
                self.assertEqual(len(store.entries()), 2)
            finally:
                reopened.close()

    def test_palette_and_windows_caption_use_light_colors(self):
        if sys.platform != "win32":
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        app = QApplication.instance() or QApplication([])
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
        dark = QPalette(QColor("#161616"))
        dark.setColor(QPalette.ColorRole.Base, QColor("#161616"))
        app.setPalette(dark)

        apply_light_theme(app)
        app.setStyleSheet(STYLE)
        palette = app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.Window).name(), WINDOW_COLOR)
        self.assertEqual(palette.color(QPalette.ColorRole.Base).name(), "#ffffff")
        self.assertEqual(palette.color(QPalette.ColorRole.WindowText).name(), TEXT_COLOR)

        window = QMainWindow()
        content = QWidget()
        window.setCentralWidget(content)
        layout = QVBoxLayout(content)
        inputs = (QLineEdit(), QPlainTextEdit(), QComboBox(), QSpinBox())
        inputs[2].setEditable(True)
        for widget in inputs:
            layout.addWidget(widget)
        window.resize(430, 330)
        window.show()
        app.processEvents()
        try:
            for widget in inputs:
                with self.subTest(input_type=type(widget).__name__):
                    rendered = widget.grab().toImage()
                    color = rendered.pixelColor(rendered.width() // 2, rendered.height() // 2)
                    self.assertGreater(color.lightness(), 220)

            if app.platformName() == "windows":
                self.assertEqual(app.styleHints().colorScheme(), Qt.ColorScheme.Light)
                get_attribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
                get_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
                get_attribute.restype = ctypes.c_long
                for attribute, expected in ((20, 0), (35, 0xF6F8F5), (36, 0x31341D)):
                    with self.subTest(attribute=attribute):
                        color = wintypes.DWORD()
                        status = get_attribute(int(window.winId()), attribute, ctypes.byref(color), ctypes.sizeof(color))
                        if status == 0:
                            self.assertEqual(color.value, expected)
        finally:
            window.close()


if __name__ == "__main__":
    unittest.main()
