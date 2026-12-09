import ctypes
import os
import sys
import unittest
from ctypes import wintypes

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import (
    QApplication, QComboBox, QLineEdit, QMainWindow, QPlainTextEdit, QSpinBox, QVBoxLayout, QWidget,
)

from main import STYLE
from questionnaire.theme import TEXT_COLOR, WINDOW_COLOR, apply_light_theme


class ThemeTest(unittest.TestCase):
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
