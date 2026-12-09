from __future__ import annotations

import ctypes
from ctypes import wintypes

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow


WINDOW_COLOR = "#f5f8f6"
TEXT_COLOR = "#1d3431"


class WindowsLightFrame(QObject):
    def __init__(self, app: QApplication):
        super().__init__(app)
        set_attribute = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
        set_attribute.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
        set_attribute.restype = ctypes.c_long
        self.set_attribute = set_attribute

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, (QMainWindow, QDialog)) and watched.isWindow():
            handle = int(watched.winId())
            # DWM color values are COLORREF (BGR), while the Qt palette uses RGB.
            attributes = ((20, 0), (35, 0xF6F8F5), (36, 0x31341D))
            for attribute, value in attributes:
                setting = wintypes.DWORD(value)
                self.set_attribute(handle, attribute, ctypes.byref(setting), ctypes.sizeof(setting))
        return False


def apply_light_theme(app: QApplication) -> None:
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.setStyle("Fusion")
    role = QPalette.ColorRole
    palette = QPalette(QColor(WINDOW_COLOR))
    colors = {
        role.Window: WINDOW_COLOR, role.WindowText: TEXT_COLOR,
        role.Base: "#ffffff", role.AlternateBase: "#edf4f2", role.Text: TEXT_COLOR,
        role.Button: "#ffffff", role.ButtonText: TEXT_COLOR, role.PlaceholderText: "#638078",
        role.ToolTipBase: "#ffffff", role.ToolTipText: TEXT_COLOR,
        role.Highlight: "#1d6e60", role.HighlightedText: "#ffffff", role.Accent: "#1d6e60",
        role.Link: "#166655", role.LinkVisited: "#514877",
    }
    for color_role, color in colors.items():
        palette.setColor(color_role, QColor(color))
    for color_role in (role.Text, role.WindowText, role.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, color_role, QColor("#638078"))
    app.setPalette(palette)

    if app.platformName() == "windows":
        app.light_window_frame = WindowsLightFrame(app)
        app.installEventFilter(app.light_window_frame)
