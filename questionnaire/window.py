from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path
from sqlite3 import Error as DatabaseError
from tempfile import TemporaryDirectory

from PIL import UnidentifiedImageError
from PySide6.QtCore import QSettings, QThread, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLineEdit, QMainWindow,
    QMenu, QMessageBox, QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from .camera import CameraPane
from .engines import ENGINE_CHOICES, ENGINE_NAMES, HYBRID, MODEL_FILES, OPENCV, EngineConfig
from .form_transfer import FORM_SUFFIX, export_form, read_form
from .forms import Field, Form, FormStore
from .handwriting import MODEL, Handwriting, HandwritingError, read_server_config, save_local_only
from .model_download import MODEL_DOWNLOADS, download_model
from .recognition import Report, process
from .review import Review
from .review_store import ReviewStore
from .scans import SUFFIXES, camera_page, file_scans, folder_scans, read_scan
from .widgets import TemplateEditor, action, label


FORM_FILTER = f"설문 양식 (*{FORM_SUFFIX})"


class BatchTask(QThread):
    progress = Signal(str, int, int)

    def __init__(self, run: Callable, parent):
        super().__init__(parent)
        self.operation = run
        self.report = None
        self.error = None

    def run(self):
        try:
            self.report = self.operation(self.isInterruptionRequested, self.progress.emit)
        except Exception as error:
            self.error = str(error)


class DownloadProgress(QDialog):
    def __init__(self, key, folder, parent):
        super().__init__(parent)
        self.setWindowTitle("모델 다운로드")
        self.status = label(f"{ENGINE_NAMES[key]} · Hugging Face", "muted")
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.cancel = QPushButton("취소")
        self.cancel.clicked.connect(self.reject)
        body = QVBoxLayout(self)
        body.addWidget(self.status)
        body.addWidget(self.progress)
        body.addWidget(self.cancel)
        self.task = BatchTask(lambda stopping, progress: download_model(key, folder, stopping, progress), self)
        self.task.progress.connect(self.show_progress)
        self.task.finished.connect(self.accept)

    def show_progress(self, _title: str, downloaded: int, total: int):
        self.progress.setRange(0, total)
        self.progress.setValue(downloaded)

    def reject(self):
        if self.task.isRunning():
            self.task.requestInterruption()
            self.cancel.setEnabled(False)
            self.status.setText("다운로드를 취소하는 중입니다.")
        else:
            super().reject()

    def exec(self):
        self.task.start()
        return super().exec()


class OllamaSettings(QDialog):
    def __init__(self, settings: QSettings, parent):
        super().__init__(parent)
        self.settings = settings
        self.task: BatchTask | None = None
        self.closing = False
        self.cloud_changed = False
        self.config_path = Path.home() / ".ollama" / "server.json"
        self.setWindowTitle("Ollama 로컬 설정")
        self.port = QSpinBox()
        self.port.setRange(1, 65535)
        self.port.setValue(settings.value("ollama_port", 11434, int))
        self.cloud = QCheckBox("Ollama 클라우드 기능 끄기")
        self.cloud.setToolTip(str(self.config_path))
        self.status = label("로컬 Ollama를 실행한 뒤 연결을 확인하거나 모델을 다운로드하세요.", "muted")
        self.original_cloud = False
        try:
            self.original_cloud = read_server_config(self.config_path).get("disable_ollama_cloud", False)
        except HandwritingError as error:
            self.status.setText(str(error))
            self.cloud.setEnabled(False)
        self.cloud.setChecked(self.original_cloud)
        self.check = QPushButton("연결·모델 확인")
        self.check.clicked.connect(lambda: self.start_task(False))
        self.download = action("OCR 모델 다운로드")
        self.download.clicked.connect(lambda: self.start_task(True))
        install = QPushButton("Ollama 설치 페이지")
        platform = "mac" if sys.platform == "darwin" else "windows"
        install.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(f"https://ollama.com/download/{platform}")))
        row = QHBoxLayout()
        row.addWidget(self.check)
        row.addWidget(self.download)
        row.addWidget(install)
        self.progress = QProgressBar()
        self.progress.hide()
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.button(QDialogButtonBox.StandardButton.Save).setText("저장")
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("닫기")
        self.buttons.accepted.connect(self.save_settings)
        self.buttons.rejected.connect(self.reject)
        body = QVBoxLayout(self)
        body.addWidget(label("한글 손글씨 OCR 및 문장 교정", "heading"))
        form = QFormLayout()
        form.addRow("로컬 주소", label("127.0.0.1"))
        form.addRow("포트", self.port)
        form.addRow("OCR 모델", label(MODEL))
        body.addLayout(form)
        body.addWidget(self.cloud)
        body.addWidget(label("클라우드 설정을 변경하면 Ollama를 종료하고 다시 실행해야 적용됩니다.", "muted"))
        body.addWidget(label("모델 다운로드에는 인터넷 연결과 약 3.3GB의 저장 공간이 필요합니다.", "muted"))
        body.addLayout(row)
        body.addWidget(self.progress)
        body.addWidget(self.status)
        body.addWidget(self.buttons)
        self.resize(560, self.sizeHint().height())

    def start_task(self, downloading: bool):
        if self.task is not None:
            return
        client = Handwriting(self.port.value())
        operation = client.download if downloading else lambda stopping, progress: client.check_model()
        task = BatchTask(operation, self)
        self.task = task
        task.progress.connect(self.show_progress)
        task.finished.connect(lambda: self.finish_task(downloading))
        for widget in (self.port, self.check, self.download, self.buttons.button(QDialogButtonBox.StandardButton.Save)):
            widget.setEnabled(False)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.setText("OCR 모델을 다운로드하는 중입니다." if downloading else "로컬 Ollama와 모델을 확인하는 중입니다.")
        task.start()

    def show_progress(self, message: str, completed: int, total: int):
        self.progress.setRange(0, total)
        self.progress.setValue(completed)
        self.status.setText(message)

    def finish_task(self, downloading: bool):
        task, self.task = self.task, None
        if self.closing:
            task.deleteLater()
            super().reject()
            return
        self.progress.hide()
        for widget in (self.port, self.check, self.download, self.buttons.button(QDialogButtonBox.StandardButton.Save)):
            widget.setEnabled(True)
        if task.error:
            self.status.setText(task.error)
        elif downloading:
            self.status.setText("OCR 모델 다운로드를 완료했습니다. 설정을 저장하면 손글씨 판독에 사용할 수 있습니다.")
        else:
            self.status.setText("연결됐습니다. 손글씨 OCR 및 문장 교정 모델이 준비되어 있습니다.")
        task.deleteLater()

    def save_settings(self):
        if self.task is not None:
            return
        self.cloud_changed = self.cloud.isEnabled() and self.cloud.isChecked() != self.original_cloud
        try:
            if self.cloud_changed:
                save_local_only(self.config_path, self.cloud.isChecked())
        except (OSError, HandwritingError) as error:
            QMessageBox.warning(self, "Ollama 설정 저장", str(error))
            return
        self.settings.setValue("ollama_port", self.port.value())
        self.accept()

    def reject(self):
        if self.task is None:
            super().reject()
            return
        self.closing = True
        self.task.requestInterruption()
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setEnabled(False)
        self.status.setText("진행 중인 작업을 중지하는 중입니다.")


class MainWindow(QMainWindow):
    def __init__(self, store: FormStore):
        super().__init__()
        self.store = store
        self.settings = QSettings("QuestionnaireTabulator", "QuestionnaireTabulator")
        self.staging = TemporaryDirectory(prefix="questionnaire-captures-")
        self.task: BatchTask | None = None
        self.setWindowTitle("설문지 집계")
        self.resize(1240, 850)
        self.setMinimumSize(960, 620)

        self.forms = QComboBox()
        self.forms.setMinimumWidth(235)
        self.forms.currentIndexChanged.connect(self.form_selection_changed)
        self.new_form = QPushButton("기준 파일로 새 양식")
        self.new_form.clicked.connect(self.create_form_from_file)
        self.edit_form = QPushButton("양식 편집")
        self.edit_form.clicked.connect(self.open_selected_form)
        self.form_management = QPushButton("양식 관리")
        form_menu = QMenu(self.form_management)
        form_menu.addAction("양식 불러오기…", self.import_form)
        self.export_form_action = form_menu.addAction("선택한 양식 내보내기…", self.export_selected_form)
        form_menu.addSeparator()
        self.delete_form_action = form_menu.addAction("선택한 양식 삭제…", self.delete_selected_form)
        self.form_management.setMenu(form_menu)
        self.engine_settings = QPushButton("판독 설정")
        self.engine_settings.clicked.connect(self.configure_engine)
        self.ocr = QCheckBox("한글 손글씨 OCR 및 문장 교정")
        self.ocr.setChecked(True)
        self.ocr.setToolTip("로컬 Ollama와 qwen3-vl:4b-instruct 모델을 사용합니다. 판독 설정에서 Ollama를 설정할 수 있습니다.")
        forms_row = QHBoxLayout()
        forms_row.addWidget(label("설문 양식", "section"))
        forms_row.addWidget(self.forms, 1)
        forms_row.addWidget(self.new_form)
        forms_row.addWidget(self.edit_form)
        forms_row.addWidget(self.form_management)
        forms_row.addWidget(self.engine_settings)
        forms_row.addWidget(self.ocr)

        self.tabs = QTabWidget()
        self.review = Review(ReviewStore(store.path.parent / "review.sqlite3"))
        self.review.quick.only_pending.setChecked(self.settings.value("quick_only_pending", True, bool))
        self.review.quick.only_pending.toggled.connect(
            lambda checked: self.settings.setValue("quick_only_pending", checked)
        )
        self.camera = CameraPane(Path(self.staging.name))
        self.tabs.addTab(self.usb_page(), "USB 스캔본")
        self.tabs.addTab(self.camera_page(), "웹캠 촬영")
        self.tabs.addTab(self.review, "검토 및 집계")
        self.tabs.currentChanged.connect(self.tab_changed)
        self.camera.changed.connect(self.update_controls)

        self.task_label = label("", "muted")
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(300)
        self.cancel = QPushButton("중지")
        self.cancel.clicked.connect(self.cancel_task)
        footer = QHBoxLayout()
        footer.addWidget(self.task_label, 1)
        footer.addWidget(self.progress)
        footer.addWidget(self.cancel)
        self.progress.hide()
        self.cancel.hide()

        shell = QWidget()
        body = QVBoxLayout(shell)
        body.setContentsMargins(22, 18, 22, 14)
        body.setSpacing(13)
        body.addWidget(label("설문지 집계", "title"))
        body.addLayout(forms_row)
        body.addWidget(self.tabs, 1)
        body.addLayout(footer)
        self.setCentralWidget(shell)
        self.reload_forms()

    def usb_page(self):
        self.folder = QLineEdit()
        self.folder.setText(self.settings.value("last_folder", "", str))
        self.folder.setPlaceholderText(r"예. E:\설문지\만족도조사")
        self.folder.textChanged.connect(self.update_controls)
        self.folder.returnPressed.connect(self.run_usb)
        browse = QPushButton("폴더 선택")
        browse.clicked.connect(self.choose_folder)
        path = QHBoxLayout()
        path.addWidget(self.folder, 1)
        path.addWidget(browse)
        self.usb_start = action("USB 자동 일괄 집계")
        self.usb_start.clicked.connect(self.run_usb)
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(26, 27, 26, 24)
        layout.addWidget(label("스캔 폴더", "heading"))
        layout.addWidget(label(
            "같은 양식의 스캔을 모아 둔 폴더를 선택하세요. 하위 폴더와 PDF의 각 페이지도 자동으로 처리합니다.",
            "muted",
        ))
        layout.addSpacing(12)
        layout.addLayout(path)
        layout.addWidget(label("PDF, HEIC/HEIF, JPG, PNG, TIFF, BMP, WebP, GIF, AVIF 등", "muted"))
        layout.addSpacing(14)
        layout.addWidget(self.usb_start)
        layout.addStretch()
        layout.addWidget(label(
            "빈 설문지가 없으면 ‘기준 파일로 새 양식’에서 같은 양식의 작성된 스캔 한 장을 고를 수 있습니다.",
            "muted",
        ))
        return content

    def camera_page(self):
        content = QWidget()
        self.camera_remove = QPushButton("마지막 촬영 제외")
        self.camera_remove.clicked.connect(self.camera.remove_last)
        self.camera_clear = QPushButton("새 촬영 묶음")
        self.camera_clear.clicked.connect(self.camera.clear_batch)
        self.camera_form = QPushButton("마지막 촬영으로 새 양식")
        self.camera_form.clicked.connect(self.create_form_from_camera)
        self.camera_start = action("촬영분 집계")
        self.camera_start.clicked.connect(self.run_camera)
        buttons = QHBoxLayout()
        buttons.addWidget(self.camera_clear)
        buttons.addWidget(self.camera_remove)
        buttons.addWidget(self.camera_form)
        buttons.addStretch()
        buttons.addWidget(self.camera_start)
        layout = QVBoxLayout(content)
        layout.addWidget(self.camera, 1)
        layout.addLayout(buttons)
        return content

    def tab_changed(self, index):
        if index != 1:
            self.camera.stop_camera()

    def reload_forms(self, select=None):
        entries = self.store.entries()
        if select is None:
            select = self.settings.value("selected_form_id", 0, int)
        self.forms.blockSignals(True)
        self.forms.clear()
        self.forms.addItem("양식 선택", None)
        for key, name in entries:
            self.forms.addItem(name, key)
        index = self.forms.findData(select)
        if index < 0 and entries:
            index = self.forms.findData(max(key for key, _ in entries))
        self.forms.setCurrentIndex(max(0, index))
        self.forms.blockSignals(False)
        self.form_selection_changed()

    def form_selection_changed(self, *_):
        selected = self.forms.currentData()
        if selected is not None:
            self.settings.setValue("selected_form_id", selected)
        self.update_controls()

    def update_controls(self, *_):
        if not hasattr(self, "camera_start"):
            return
        idle = self.task is None
        form_available = self.forms.currentData() is not None
        self.edit_form.setEnabled(idle and form_available)
        self.form_management.setEnabled(idle)
        self.engine_settings.setEnabled(idle)
        self.export_form_action.setEnabled(idle and form_available)
        self.delete_form_action.setEnabled(idle and form_available)
        self.usb_start.setEnabled(idle and form_available and bool(self.folder.text().strip()))
        captured = bool(self.camera.scans) and not self.camera.capturing
        self.camera_start.setEnabled(idle and captured and form_available)
        self.camera_form.setEnabled(idle and captured)
        self.camera_clear.setEnabled(idle and captured)
        self.camera_remove.setEnabled(idle and captured)

    def choose_folder(self):
        starting = self.folder.text().strip()
        options = QFileDialog.Option.ShowDirsOnly
        if sys.platform == "win32":
            # The Windows native folder picker hides files inside the selected directory.
            options = QFileDialog.Option.DontUseNativeDialog
        chosen = QFileDialog.getExistingDirectory(self, "USB 또는 스캔 폴더 선택", starting, options=options)
        if chosen:
            self.folder.setText(chosen)

    def engine_config(self) -> EngineConfig:
        engine = self.settings.value("engine", OPENCV, str)
        model = self.settings.value("hybrid_model", "efficientnet", str)
        folder = self.settings.value("model_folder", "", str)
        return EngineConfig(
            engine if engine in ENGINE_CHOICES else OPENCV,
            self.settings.value("engine_device", "auto", str),
            model if model in MODEL_FILES else "efficientnet",
            self.settings.value("compare_engines", False, bool),
            Path(folder).expanduser() if folder else self.store.path.parent / "models",
            opencv_enhanced=self.settings.value("opencv_enhanced", False, bool),
        )

    def configure_engine(self):
        config = self.engine_config()
        dialog = QDialog(self)
        dialog.setWindowTitle("객관식 판독 설정")
        engine, device, partner = QComboBox(), QComboBox(), QComboBox()
        for key, name in ENGINE_CHOICES.items():
            engine.addItem(name, key)
        accelerated = ("coreml", "Apple GPU · Core ML") if sys.platform == "darwin" else ("cuda", "NVIDIA CUDA")
        for key, name in (("auto", "자동 · GPU 우선"), ("cpu", "CPU"), accelerated):
            device.addItem(name, key)
        for key, (name, _) in MODEL_FILES.items():
            partner.addItem(name, key)
        engine.setCurrentIndex(engine.findData(config.engine))
        device.setCurrentIndex(max(0, device.findData(config.device)))
        partner.setCurrentIndex(partner.findData(config.hybrid_model))
        partner.setEnabled(config.engine == HYBRID)
        engine.currentIndexChanged.connect(lambda: partner.setEnabled(engine.currentData() == HYBRID))
        enhanced = QCheckBox("OpenCV 개선판 사용")
        enhanced.setToolTip("OpenCV OMR에서 넓은 칸의 얇은 체크와 동그라미를 획 모양까지 보고 판독합니다.")
        enhanced.setChecked(config.opencv_enhanced)
        enhanced.setEnabled(config.engine == OPENCV)
        engine.currentIndexChanged.connect(lambda: enhanced.setEnabled(engine.currentData() == OPENCV))
        compare = QCheckBox("사용 가능한 엔진의 결과와 시간 비교")
        compare.setChecked(config.compare)
        folder = QLineEdit(str(config.model_folder or ""))
        folder.setPlaceholderText("추가 ONNX 모델이 있는 폴더")
        browse = QPushButton("폴더 선택")
        download = QPushButton("모델 다운로드")
        download_menu = QMenu(download)
        download.setMenu(download_menu)

        def fetch_model(key: str):
            destination = Path(folder.text().strip()).expanduser() if folder.text().strip() else self.store.path.parent / "models"
            progress = DownloadProgress(key, destination, dialog)
            progress.exec()
            if progress.task.error:
                QMessageBox.warning(dialog, "모델 다운로드", progress.task.error)
            elif progress.task.report is not None:
                folder.setText(str(destination))
                QMessageBox.information(dialog, "모델 다운로드", f"{progress.task.report.name} 모델을 저장했습니다.")
            progress.deleteLater()

        for key in MODEL_DOWNLOADS:
            download_menu.addAction(ENGINE_NAMES[key], lambda checked=False, model=key: fetch_model(model))

        def select_models():
            chosen = QFileDialog.getExistingDirectory(dialog, "모델 폴더 선택", folder.text())
            if chosen:
                folder.setText(chosen)

        browse.clicked.connect(select_models)
        folder_row = QHBoxLayout()
        folder_row.addWidget(folder, 1)
        folder_row.addWidget(browse)
        folder_row.addWidget(download)
        options = QFormLayout(dialog)
        options.addRow("엔진", engine)
        options.addRow("", enhanced)
        options.addRow("교차 검증 모델", partner)
        options.addRow("AI 연산 장치", device)
        options.addRow("추가 모델 폴더", folder_row)
        options.addRow(label("SmallOMRNet은 omr_model.onnx, YOLO12n은 checkbox_yolo12n.onnx 파일을 사용합니다.", "muted"))
        options.addRow(compare)
        ollama = QPushButton("Ollama 로컬 설정…")
        ollama.clicked.connect(self.configure_ollama)
        options.addRow("손글씨 OCR", ollama)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("저장")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        options.addRow(buttons)
        dialog.resize(520, dialog.sizeHint().height())
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.settings.setValue("engine", engine.currentData())
        self.settings.setValue("engine_device", device.currentData())
        self.settings.setValue("hybrid_model", partner.currentData())
        self.settings.setValue("compare_engines", compare.isChecked())
        self.settings.setValue("opencv_enhanced", enhanced.isChecked())
        self.settings.setValue("model_folder", folder.text().strip())

    def configure_ollama(self):
        dialog = OllamaSettings(self.settings, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.task_label.setText("Ollama 설정을 저장했습니다." + (
                " 클라우드 설정을 적용하려면 Ollama를 종료한 뒤 다시 실행하세요." if dialog.cloud_changed else ""
            ))
        dialog.deleteLater()

    def create_form_from_file(self):
        suffixes = " ".join(f"*{ext}" for ext in sorted(SUFFIXES))
        path, _ = QFileDialog.getOpenFileName(
            self, "빈 설문지 또는 작성된 스캔 선택", self.folder.text(),
            f"모든 파일 (*);;스캔 및 이미지 ({suffixes})",
        )
        if not path:
            return
        try:
            pages = file_scans(Path(path))
            index = 1
            if len(pages) > 1:
                index, ok = QInputDialog.getInt(self, "기준 페이지", "페이지 번호", 1, 1, len(pages))
                if not ok:
                    return
            self.new_template(read_scan(pages[index - 1]))
        except UnidentifiedImageError:
            QMessageBox.warning(self, "기준 이미지", "PDF 또는 지원되는 이미지 파일을 선택해 주세요.")
        except Exception as error:
            QMessageBox.warning(self, "기준 이미지", str(error))

    def create_form_from_camera(self):
        try:
            page, _ = camera_page(read_scan(self.camera.scans[-1]))
            self.new_template(page)
        except Exception as error:
            QMessageBox.warning(self, "기준 이미지", str(error))

    def new_template(self, image):
        self.edit_template(Form("", False, [Field("문항 1", "single", [])], image))

    def open_selected_form(self):
        form = self.selected_form()
        if form is not None:
            self.edit_template(form)

    def import_form(self):
        path, _ = QFileDialog.getOpenFileName(self, "양식 불러오기", "", FORM_FILTER)
        if not path:
            return
        try:
            form = read_form(Path(path))
            saved_id = self.store.save(form, rename_on_duplicate=True)
        except (OSError, ValueError, DatabaseError) as error:
            QMessageBox.warning(self, "양식 불러오기", str(error))
            return
        self.reload_forms(saved_id)
        self.task_label.setText(f"양식을 불러왔습니다.  ·  {self.forms.currentText()}")

    def export_selected_form(self):
        form = self.selected_form()
        if form is None:
            return
        dialog = QFileDialog(self, "양식 내보내기", "", FORM_FILTER)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix(FORM_SUFFIX.lstrip("."))
        dialog.selectFile(f"설문 양식{FORM_SUFFIX}")
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        path = Path(dialog.selectedFiles()[0])
        try:
            export_form(path, form)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "양식 내보내기", str(error))
            return
        self.task_label.setText(f"양식을 내보냈습니다.  ·  {path.name}")

    def delete_selected_form(self):
        key = self.forms.currentData()
        if key is None:
            return
        name = self.forms.currentText()
        confirmation = QMessageBox(
            QMessageBox.Icon.Warning, "양식 삭제",
            f"‘{name}’ 양식을 삭제할까요?\n삭제한 양식은 앱에서 복구할 수 없습니다.", parent=self,
        )
        confirmation.setTextFormat(Qt.TextFormat.PlainText)
        delete = confirmation.addButton("삭제", QMessageBox.ButtonRole.DestructiveRole)
        cancel = confirmation.addButton("취소", QMessageBox.ButtonRole.RejectRole)
        confirmation.setDefaultButton(cancel)
        confirmation.setEscapeButton(cancel)
        confirmation.exec()
        if confirmation.clickedButton() is not delete:
            return

        try:
            self.store.delete(key, name)
        except (ValueError, DatabaseError) as error:
            self.reload_forms()
            QMessageBox.warning(self, "양식 삭제", str(error))
            return
        if self.settings.value("selected_form_id", 0, int) == key:
            self.settings.remove("selected_form_id")
        self.reload_forms()
        self.task_label.setText(f"양식을 삭제했습니다.  ·  {name}")

    def edit_template(self, form: Form):
        editor = TemplateEditor(form, self.store, self)
        if editor.exec() == QDialog.DialogCode.Accepted:
            self.reload_forms(editor.saved_id)

    def selected_form(self):
        key = self.forms.currentData()
        if key is None:
            return None
        try:
            return self.store.get(key)
        except Exception as error:
            QMessageBox.warning(self, "양식 확인", str(error))
            return None

    def can_replace_report(self) -> bool:
        saved = self.review.report is None and self.review.checkpoint.unexported()
        if not (self.review.dirty or self.review.quick.drafts or saved):
            return True
        return QMessageBox.question(
            self, "검토 기록 교체", "엑셀에 저장하지 않은 검토 기록이 있습니다. 새 집계가 끝나면 이전 기록이 교체됩니다. 계속하시겠습니까?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        ) == QMessageBox.StandardButton.Yes

    def run_usb(self):
        if not self.usb_start.isEnabled():
            return
        form = self.selected_form()
        if form is None or not self.can_replace_report():
            return
        folder = Path(self.folder.text().strip().strip('"')).expanduser()
        use_ocr = self.ocr.isChecked()
        config = self.engine_config()
        writer = Handwriting(self.settings.value("ollama_port", 11434, int))

        def run(stopping, progress):
            scans, issues = folder_scans(folder, stopping)
            if not scans and not issues and not stopping():
                raise ValueError("폴더에 지원되는 스캔 파일이 없습니다.")
            if stopping():
                return Report(form, issues=issues, cancelled=True)
            return process(form, scans, issues, use_ocr, stopping, progress, writer=writer, engine_config=config)

        self.settings.setValue("last_folder", str(folder))
        self.start_task(run, "USB에서 스캔 파일을 찾고 있습니다.")

    def run_camera(self):
        if not self.camera_start.isEnabled():
            return
        form = self.selected_form()
        if form is None or not self.can_replace_report():
            return
        self.camera.stop_camera()
        scans, use_ocr = list(self.camera.scans), self.ocr.isChecked()
        config = self.engine_config()
        writer = Handwriting(self.settings.value("ollama_port", 11434, int))
        self.start_task(lambda stopping, progress: process(form, scans, [], use_ocr, stopping, progress,
                                                         writer=writer, engine_config=config),
                        "촬영한 설문지를 처리하고 있습니다.")

    def start_task(self, operation, status):
        self.task = BatchTask(operation, self)
        self.task.progress.connect(self.show_progress)
        self.task.finished.connect(self.finish_task)
        self.tabs.setEnabled(False)
        self.forms.setEnabled(False)
        self.ocr.setEnabled(False)
        self.new_form.setEnabled(False)
        self.task_label.setText(status)
        self.progress.setRange(0, 0)
        self.progress.show()
        self.cancel.setEnabled(True)
        self.cancel.show()
        self.update_controls()
        self.task.start()

    def show_progress(self, title, done, total):
        self.progress.setRange(0, total)
        self.progress.setValue(done)
        if self.cancel.isEnabled():
            self.task_label.setText(f"{done + 1}/{total} 처리 중   ·   {title}")

    def cancel_task(self):
        if self.task is not None:
            self.task.requestInterruption()
            self.cancel.setEnabled(False)
            self.task_label.setText("현재 처리 중인 요청이 끝나면 중지합니다.")

    def finish_task(self):
        task, self.task = self.task, None
        self.progress.hide()
        self.cancel.hide()
        self.tabs.setEnabled(True)
        self.forms.setEnabled(True)
        self.new_form.setEnabled(True)
        self.ocr.setEnabled(True)
        self.update_controls()
        if task.error:
            self.task_label.setText("집계 작업을 완료하지 못했습니다.")
            QMessageBox.warning(self, "처리 오류", task.error)
        elif task.report.pages or task.report.issues or not task.report.cancelled:
            self.review.set_report(task.report)
            self.tabs.setCurrentIndex(2)
            self.task_label.setText("일괄 처리 완료" if not task.report.cancelled else "작업 중지")
        else:
            self.task_label.setText("작업 중지")
        task.deleteLater()

    def closeEvent(self, event):
        if self.task is not None:
            self.cancel_task()
            event.ignore()
        elif self.review.report is None or self.review.session is not None or self.can_replace_report():
            if not self.review.save_quick_position() and QMessageBox.question(
                self, "검토 기록 저장", "마지막 검토 위치와 미확정 입력을 저장하지 못했습니다. 종료할까요?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
            ) != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
            self.camera.stop_camera()
            self.staging.cleanup()
            event.accept()
        else:
            event.ignore()
