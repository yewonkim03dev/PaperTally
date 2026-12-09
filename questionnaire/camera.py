from __future__ import annotations

from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QCameraPermission, Qt, Signal
from PySide6.QtMultimedia import QCamera, QImageCapture, QMediaCaptureSession, QMediaDevices
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import QApplication, QComboBox, QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from .scans import Scan
from .widgets import action, label


class CameraPane(QWidget):
    changed = Signal()

    def __init__(self, directory: Path):
        super().__init__()
        self.directory = directory
        self.scans: list[Scan] = []
        self.devices = QMediaDevices(self)
        self.devices.videoInputsChanged.connect(self.refresh_devices)
        self.selector = QComboBox()
        self.start = QPushButton("카메라 켜기")
        self.stop = QPushButton("카메라 끄기")
        self.shutter = action("한 장 촬영")
        self.status = label("설문지가 화면에 가득 차도록 놓고 촬영하세요.", "muted")
        self.video = QVideoWidget()
        self.video.setMinimumHeight(260)
        self.session = QMediaCaptureSession(self)
        self.capture = QImageCapture(self)
        self.capture.setFileFormat(QImageCapture.FileFormat.JPEG)
        self.capture.setQuality(QImageCapture.Quality.VeryHighQuality)
        self.session.setImageCapture(self.capture)
        self.session.setVideoOutput(self.video)
        self.camera = None
        self.capturing = False
        self.sequence = 0

        controls = QHBoxLayout()
        controls.addWidget(self.selector, 1)
        controls.addWidget(self.start)
        controls.addWidget(self.stop)
        controls.addWidget(self.shutter)
        layout = QVBoxLayout(self)
        layout.addLayout(controls)
        layout.addWidget(self.video, 1)
        layout.addWidget(self.status)

        self.start.clicked.connect(self.request_start)
        self.stop.clicked.connect(self.stop_camera)
        self.shutter.clicked.connect(self.take_picture)
        self.capture.readyForCaptureChanged.connect(self.update_controls)
        self.capture.imageSaved.connect(self.save_capture)
        self.capture.errorOccurred.connect(self.capture_error)
        self.refresh_devices()

    def refresh_devices(self):
        previous = self.selector.currentData()
        self.selector.clear()
        for device in self.devices.videoInputs():
            self.selector.addItem(device.description(), device)
        index = self.selector.findData(previous)
        if index >= 0:
            self.selector.setCurrentIndex(index)
        self.update_controls()

    def update_controls(self, *_):
        active = self.camera is not None and self.camera.isActive()
        self.start.setEnabled(self.selector.count() > 0 and not active)
        self.stop.setEnabled(active and not self.capturing)
        self.selector.setEnabled(not active)
        self.shutter.setEnabled(active and self.capture.isReadyForCapture() and not self.capturing)
        self.changed.emit()

    def request_start(self):
        app = QApplication.instance()
        permission = QCameraPermission()
        status = app.checkPermission(permission)
        if status == Qt.PermissionStatus.Undetermined:
            app.requestPermission(permission, self, self.permission_result)
        elif status == Qt.PermissionStatus.Granted:
            self.start_camera()
        else:
            self.status.setText("운영체제 설정에서 이 앱의 카메라 접근을 허용해 주세요.")

    def permission_result(self, permission):
        if permission.status() == Qt.PermissionStatus.Granted and self.isVisible():
            self.start_camera()
        elif permission.status() == Qt.PermissionStatus.Denied:
            self.status.setText("카메라 접근 권한이 거부되었습니다.")

    def start_camera(self):
        self.stop_camera()
        device = self.selector.currentData()
        if device is None:
            return
        self.camera = QCamera(device, self)
        formats = [fmt for fmt in device.videoFormats() if fmt.maxFrameRate() >= 12]
        if formats:
            def quality(fmt):
                size = fmt.resolution()
                pixels = size.width() * size.height()
                return min(pixels, 2_300_000), pixels <= 2_300_000, fmt.maxFrameRate()
            self.camera.setCameraFormat(max(formats, key=quality))
        self.camera.activeChanged.connect(self.update_controls)
        self.camera.errorOccurred.connect(self.camera_error)
        self.session.setCamera(self.camera)
        self.camera.start()

    def stop_camera(self):
        if self.camera is not None:
            camera, self.camera = self.camera, None
            camera.stop()
            self.session.setCamera(None)
            camera.deleteLater()
        self.capturing = False
        self.update_controls()

    def take_picture(self):
        if not self.capture.isReadyForCapture() or self.capturing:
            return
        self.capturing = True
        self.update_controls()
        path = self.directory / f"capture-{uuid4().hex}.jpg"
        if self.capture.captureToFile(str(path)) < 0:
            self.capture_error(0, None, "촬영하지 못했습니다.")

    def save_capture(self, _id, filename):
        self.capturing = False
        self.sequence += 1
        self.scans.append(Scan(Path(filename), 0, f"웹캠 {self.sequence:03d}", camera=True))
        self.status.setText(f"{len(self.scans)}장 촬영됨")
        self.update_controls()

    def remove_last(self):
        if self.scans:
            # Keep the temporary image available to any report already using it.
            self.scans.pop()
            self.status.setText(f"{len(self.scans)}장 촬영됨")
            self.changed.emit()

    def clear_batch(self):
        self.scans.clear()
        self.status.setText("새 촬영 묶음을 시작할 수 있습니다.")
        self.changed.emit()

    def capture_error(self, _id, _error, message):
        self.capturing = False
        self.status.setText(message)
        self.update_controls()

    def camera_error(self, _error, message):
        self.status.setText(message)
        self.update_controls()
