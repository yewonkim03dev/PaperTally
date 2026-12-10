from __future__ import annotations

import sys
from pathlib import Path
from sqlite3 import Error as DatabaseError
from tempfile import TemporaryDirectory

import numpy as np
from PIL import Image
from PySide6.QtCore import QStandardPaths
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from questionnaire.engines import EngineConfig, ModelEngine, Region
from questionnaire.forms import Box, FormStore
from questionnaire.scans import file_scans, read_scan
from questionnaire.theme import apply_light_theme
from questionnaire.window import MainWindow

STYLE = """
QMainWindow, QDialog { background: #f5f8f6; }
QWidget { color: #1d3431; }
QLabel[role="title"] { font-size: 26px; font-weight: 700; color: #193b34; }
QLabel[role="heading"] { font-size: 21px; font-weight: 650; }
QLabel[role="section"] { font-weight: 650; }
QLabel[role="muted"] { color: #4c6760; }
QLineEdit, QAbstractSpinBox, QComboBox, QPlainTextEdit, QListWidget, QTableWidget {
    background: #fff; border: 1px solid #bacdc5; border-radius: 5px; padding: 5px;
    selection-background-color: #1d6e60; selection-color: #fff;
}
QComboBox:disabled {
    background: #e4eae6; border-color: #cbd5ce; color: #77897f;
}
QPushButton {
    background: #fff; border: 1px solid #a7c1b6; border-radius: 5px; padding: 7px 12px;
}
QPushButton:hover { background: #e9f3ee; }
QPushButton[primary="true"] { background: #21675a; border-color: #21675a; color: white; font-weight: 650; }
QPushButton[primary="true"]:hover { background: #18584d; }
QPushButton:disabled, QPushButton[primary="true"]:disabled {
    background: #ecf1ed; border-color: #d4e0d9; color: #638078;
}
QTabWidget::pane { background: #fbfdfb; border: 1px solid #cadbd3; }
QTabBar::tab { background: #e7efea; border: 1px solid #cadbd3; padding: 8px 19px; margin-right: 3px; }
QTabBar::tab:selected { background: #fbfdfb; color: #175749; font-weight: 650; }
QSplitter::handle { background: #dfe9e3; width: 5px; }
"""


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("QuestionnaireTabulator")
    app.setApplicationDisplayName("설문지 집계")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parent / "assets" / "questionnaire.ico")))
    apply_light_theme(app)
    app.setStyleSheet(STYLE)
    if "--smoke-test" in sys.argv:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for codec, name in [("HEIF", "기준.HEIC"), ("AVIF", "응답.avif"), ("JPEG2000", "응답.jp2")]:
                path = root / name
                Image.new("RGB", (96, 96), "white").save(path, format=codec)
                scan, = file_scans(path)
                if read_scan(scan).shape != (96, 96):
                    return 1
            classifier = ModelEngine("efficientnet", EngineConfig(device="cpu"))
            sample = np.full((36, 36), 255, np.uint8)
            region = Region(Box(0, 0, 36, 36), np.int32([(8, 8), (27, 8), (27, 27), (8, 27)]))
            if len(classifier.marks(sample, [region], lambda: False)) != 1:
                return 1
            window = MainWindow(FormStore(root / "forms.sqlite3"))
            if window.windowIcon().pixmap(16, 16).isNull():
                return 1
            window.show()
            app.processEvents()
            return 0 if window.close() else 1

    try:
        location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
        window = MainWindow(FormStore(Path(location) / "forms.sqlite3"))
    except (OSError, ValueError, RuntimeError, DatabaseError) as error:
        QMessageBox.critical(None, "설문지 집계 시작 오류", str(error))
        return 1
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
