from __future__ import annotations

from copy import deepcopy

import numpy as np
from PySide6.QtCore import QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox, QPushButton, QRubberBand, QSpinBox,
    QSplitter, QVBoxLayout, QWidget,
)

from .forms import Box, Field, Form, FormStore, Option


def label(text: str, role: str = "") -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    if role:
        widget.setProperty("role", role)
    return widget


def action(text: str) -> QPushButton:
    button = QPushButton(text)
    button.setProperty("primary", True)
    return button


class Canvas(QGraphicsView):
    box_drawn = Signal(object)

    def __init__(self, editable: bool = False):
        super().__init__()
        self.editable = editable
        self.surface = QGraphicsScene(self)
        self.setScene(self.surface)
        self.setBackgroundBrush(QColor("#e4eae6"))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.NoDrag if editable else QGraphicsView.DragMode.ScrollHandDrag)
        self.band = QRubberBand(QRubberBand.Shape.Rectangle, self.viewport())
        self.start = None
        self.overlays = []
        self.fitted = True
        self.setMinimumSize(QSize(260, 270))

    def show_image(self, data: np.ndarray | None) -> None:
        self.surface.clear()
        self.overlays.clear()
        self.surface.setSceneRect(QRectF())
        if data is not None:
            height, width = data.shape
            image = QImage(data.data, width, height, data.strides[0], QImage.Format.Format_Grayscale8)
            self.surface.addPixmap(QPixmap.fromImage(image))
            self.surface.setSceneRect(0, 0, width, height)
        self.fit()

    def fit(self) -> None:
        self.fitted = True
        self.resetTransform()
        if self.surface.items():
            self.fitInView(self.surface.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    def fit_region(self, region: QRectF, factor: float = 1.0) -> None:
        self.fitInView(region, Qt.AspectRatioMode.KeepAspectRatio)
        if factor != 1.0:
            self.scale(factor, factor)
            self.centerOn(region.center())

    def set_boxes(self, boxes: list[tuple[Box, bool]]) -> None:
        for overlay in self.overlays:
            self.surface.removeItem(overlay)
        self.overlays.clear()
        for box, selected in boxes:
            pen = QPen(QColor("#bd5a20" if selected else "#168471"))
            pen.setWidthF(2)
            pen.setCosmetic(True)
            self.overlays.append(self.surface.addRect(box.x, box.y, box.width, box.height, pen))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fitted:
            self.fit()

    def wheelEvent(self, event):
        if self.surface.items():
            self.fitted = False
            factor = 1.17 if event.angleDelta().y() > 0 else 1 / 1.17
            if 0.05 <= self.transform().m11() * factor <= 5:
                self.scale(factor, factor)
            event.accept()
        else:
            super().wheelEvent(event)

    def mouseDoubleClickEvent(self, event):
        if not self.editable:
            self.fit()
        super().mouseDoubleClickEvent(event)

    def mousePressEvent(self, event):
        if self.editable and event.button() == Qt.MouseButton.LeftButton and self.surface.items():
            self.start = event.position().toPoint()
            self.band.setGeometry(QRect(self.start, QSize()))
            self.band.show()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.start is not None:
            self.band.setGeometry(QRect(self.start, event.position().toPoint()).normalized())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.start is None:
            super().mouseReleaseEvent(event)
            return
        self.band.hide()
        area = QRectF(
            self.mapToScene(self.start), self.mapToScene(event.position().toPoint())
        ).normalized().intersected(self.surface.sceneRect())
        self.start = None
        box = Box(round(area.left()), round(area.top()), int(area.width()), int(area.height()))
        if min(box.width, box.height) >= 5:
            self.box_drawn.emit(box)
        event.accept()


class TemplateEditor(QDialog):
    def __init__(self, form: Form, store: FormStore, parent: QWidget):
        super().__init__(parent)
        self.form = deepcopy(form)
        self.store = store
        self.saved_id = None
        self.setWindowTitle("설문 양식 등록" if form.id is None else "설문 양식 편집")
        self.resize(1080, 760)
        self.name = QLineEdit(form.name)
        self.name.setPlaceholderText("예. 이용자 만족도 조사")
        self.blank = QCheckBox("기준 이미지가 미작성 원본입니다")
        self.blank.setChecked(form.blank)
        self.fields = QListWidget()
        self.fields.setMaximumHeight(145)
        self.field_name = QLineEdit()
        self.kind = QComboBox()
        for title, value in [("객관식 · 하나 선택", "single"), ("객관식 · 여러 개 선택", "multi"),
                             ("주관식 · 한글 손글씨", "text")]:
            self.kind.addItem(title, value)
        self.options = QListWidget()
        self.options.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.options.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.options.setDragDropOverwriteMode(False)
        self.option_name = QLineEdit()
        self.option_name.setPlaceholderText("선택지 이름")
        self.canvas = Canvas(editable=True)
        self.canvas.show_image(self.form.reference)
        self.instruction = label("", "muted")
        self.editor = QWidget()
        self.redraw_option = QPushButton("영역 다시 지정")
        self.redraw_option.setCheckable(True)
        self.remove_option = QPushButton("선택지 삭제")
        self.copy_button = QPushButton("선택지 복사…")
        self.copy_status = label("", "muted")
        self.copy_status.hide()
        add_field = QPushButton("문항 추가")
        remove_field = QPushButton("문항 삭제")
        fit = QPushButton("페이지 맞춤")
        fit.clicked.connect(self.canvas.fit)

        side = QVBoxLayout()
        side.addWidget(label("문항", "section"))
        side.addWidget(self.fields)
        buttons = QHBoxLayout()
        buttons.addWidget(add_field)
        buttons.addWidget(remove_field)
        side.addLayout(buttons)
        rules = QFormLayout()
        rules.addRow("문항 이름", self.field_name)
        rules.addRow("응답 유형", self.kind)
        edit = QVBoxLayout(self.editor)
        edit.setContentsMargins(0, 0, 0, 0)
        edit.addLayout(rules)
        edit.addWidget(self.copy_button)
        edit.addWidget(self.copy_status)
        edit.addWidget(self.instruction)
        edit.addWidget(self.options, 1)
        edit.addWidget(self.option_name)
        option_buttons = QHBoxLayout()
        option_buttons.addWidget(self.redraw_option)
        option_buttons.addWidget(self.remove_option)
        edit.addLayout(option_buttons)
        side.addWidget(self.editor, 1)
        sidebar = QWidget()
        sidebar.setMinimumWidth(320)
        sidebar.setLayout(side)

        viewer = QWidget()
        page = QVBoxLayout(viewer)
        page.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(label("기준 이미지 · 스크롤로 확대", "muted"), 1)
        top.addWidget(fit)
        page.addLayout(top)
        page.addWidget(self.canvas)
        split = QSplitter()
        split.addWidget(sidebar)
        split.addWidget(viewer)
        split.setSizes([330, 720])
        split.setChildrenCollapsible(False)

        foot = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        foot.button(QDialogButtonBox.StandardButton.Save).setText("양식 저장")
        foot.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        foot.accepted.connect(self.save)
        foot.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(label("양식 이름", "section"))
        layout.addWidget(self.name)
        layout.addWidget(self.blank)
        layout.addWidget(split, 1)
        layout.addWidget(foot)

        self.fields.currentRowChanged.connect(self.load_field)
        self.options.currentRowChanged.connect(self.show_option)
        self.options.model().rowsMoved.connect(self.move_options)
        self.canvas.box_drawn.connect(self.add_box)
        self.field_name.textEdited.connect(self.rename_field)
        self.option_name.textEdited.connect(self.rename_option)
        self.kind.currentIndexChanged.connect(self.change_kind)
        add_field.clicked.connect(self.add_field)
        remove_field.clicked.connect(self.delete_field)
        self.copy_button.clicked.connect(self.copy_choices)
        self.redraw_option.toggled.connect(self.update_draw_hint)
        self.remove_option.clicked.connect(self.delete_option)
        self.fields.addItems([field.name for field in self.form.fields])
        self.fields.setCurrentRow(0)

    def copy_choices(self):
        source = self.fields.currentRow()
        question = self.field()
        if question is None or question.kind == "text" or not question.options:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("선택지 복사")
        start = QSpinBox()
        start.setObjectName("copyStart")
        start.setRange(1, len(self.form.fields) + 1)
        start.setValue(source + 2)
        last = QSpinBox()
        last.setObjectName("copyLast")
        last.setRange(start.value(), max(9999, len(self.form.fields) + 1))
        last.setValue(max(start.value(), len(self.form.fields)))
        start.valueChanged.connect(last.setMinimum)
        controls = QFormLayout()
        controls.addRow("시작 문항 번호", start)
        controls.addRow("마지막 문항 번호", last)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("복사")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("취소")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(f"{source + 1}번 · {question.name}", "section"))
        layout.addWidget(label("선택지 이름은 순서대로 복사됩니다. 기존 응답 영역은 그대로 사용합니다.", "muted"))
        layout.addLayout(controls)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        try:
            copied, skipped = self.form.copy_choice_names(source, start.value() - 1, last.value() - 1)
        except ValueError as error:
            QMessageBox.warning(self, "선택지 복사", str(error))
            return
        self.fields.addItems([field.name for field in self.form.fields[self.fields.count():]])
        status = f"{copied}개 문항에 선택지 이름을 복사했습니다."
        if skipped:
            status += f" 주관식이거나 선택지가 더 많은 {skipped}개 문항은 건너뛰었습니다."
        self.copy_status.setText(status)
        self.copy_status.show()

    def field(self) -> Field | None:
        index = self.fields.currentRow()
        return self.form.fields[index] if index >= 0 else None

    def load_field(self, _row):
        field = self.field()
        self.editor.setEnabled(field is not None)
        self.field_name.setText(field.name if field else "")
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(field.kind) if field else -1)
        self.kind.blockSignals(False)
        self.reload_options()

    def reload_options(self, selected: int = -1) -> None:
        field = self.field()
        handwriting = field is not None and field.kind == "text"
        self.copy_button.setEnabled(bool(field and field.options and not handwriting))
        self.options.setDragEnabled(bool(field and not handwriting and len(field.options) > 1))
        if field and selected < 0:
            selected = next((number for number, option in enumerate(field.options) if option.box is None), -1)
        self.options.blockSignals(True)
        self.options.clear()
        if field:
            self.options.addItems([self.option_label(number, option) for number, option in enumerate(field.options)])
            for row in range(self.options.count()):
                item = self.options.item(row)
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)
        self.options.setCurrentRow(selected)
        self.options.blockSignals(False)
        self.show_option(selected)

    def show_option(self, index):
        field = self.field()
        options = field.options if field else []
        current = options[index] if 0 <= index < len(options) else None
        self.redraw_option.setChecked(False)
        self.redraw_option.setEnabled(bool(current and current.box and (field.kind != "text" or len(options) == 1)))
        self.option_name.setEnabled(current is not None and field.kind != "text")
        self.option_name.setText(current.name if current else "")
        self.remove_option.setText("영역 삭제" if field and field.kind == "text" else "선택지 삭제")
        self.remove_option.setEnabled(current is not None)
        self.canvas.set_boxes([(option.box, number == index) for number, option in enumerate(options)
                               if option.box is not None])
        self.update_draw_hint()

    def update_draw_hint(self):
        replacing = self.redraw_option.isChecked()
        self.redraw_option.setText("재지정 취소" if replacing else "영역 다시 지정")
        field = self.field()
        if replacing:
            message = "선택한 응답의 새 영역을 오른쪽 이미지에서 드래그하세요."
        elif field and field.kind == "text":
            message = "오른쪽 이미지에서 손글씨 답변이 들어갈 칸 전체를 드래그하세요."
        elif field and any(option.box is None for option in field.options):
            message = "영역 미지정 선택지에 맞춰 오른쪽 이미지에서 표시할 부분을 드래그하세요."
        else:
            message = "이미지에서 드래그하여 선택지를 추가하세요. 목록에서 끌어 순서를 바꿀 수 있습니다."
        self.instruction.setText(message)

    def move_options(self, _parent, first, last, _destination, destination_row):
        options = self.field().options
        moved = options[first:last + 1]
        del options[first:last + 1]
        index = destination_row - len(moved) if destination_row > first else destination_row
        options[index:index] = moved
        for row, option in enumerate(options):
            self.options.item(row).setText(self.option_label(row, option))
        self.options.setCurrentRow(index)
        self.show_option(index)

    def add_field(self):
        question = self.form.add_question()
        self.fields.addItem(question.name)
        self.fields.setCurrentRow(self.fields.count() - 1)

    def delete_field(self):
        index = self.fields.currentRow()
        if index >= 0:
            self.form.fields.pop(index)
            self.fields.takeItem(index)
            self.load_field(self.fields.currentRow())

    def rename_field(self, text):
        self.field().name = text
        self.fields.currentItem().setText(text or "이름 없는 문항")

    def change_kind(self):
        field = self.field()
        if field is not None:
            field.kind = self.kind.currentData()
            self.reload_options()

    def add_box(self, box):
        field = self.field()
        if field is None:
            return
        selected = self.options.currentRow()
        if self.redraw_option.isChecked() and selected >= 0:
            field.options[selected].box = box
            self.reload_options(selected)
            return
        if field.kind == "text":
            field.options[:] = [Option("손글씨", box)]
            self.reload_options(0)
        else:
            pending = [index for index, option in enumerate(field.options) if option.box is None]
            if pending:
                index = selected if selected in pending else pending[0]
                field.options[index].box = box
                pending.remove(index)
                self.reload_options(pending[0] if pending else index)
                return
            number = len(field.options) + 1
            names = {opt.name for opt in field.options}
            while f"선택지 {number}" in names:
                number += 1
            field.options.append(Option(f"선택지 {number}", box))
            self.reload_options(len(field.options) - 1)
        if self.option_name.isEnabled():
            self.option_name.setFocus()
            self.option_name.selectAll()

    @staticmethod
    def option_label(number, option):
        suffix = " · 영역 미지정" if option.box is None else ""
        return f"{number + 1}. {option.name}{suffix}"

    def rename_option(self, text):
        number = self.options.currentRow()
        if number >= 0:
            option = self.field().options[number]
            option.name = text
            self.options.currentItem().setText(self.option_label(number, option))

    def delete_option(self):
        number = self.options.currentRow()
        if number >= 0:
            self.field().options.pop(number)
            self.reload_options(min(number, len(self.field().options) - 1))

    def save(self):
        self.form.name = self.name.text().strip()
        self.form.blank = self.blank.isChecked()
        for field in self.form.fields:
            field.name = field.name.strip()
            for option in field.options:
                option.name = option.name.strip()
        try:
            self.saved_id = self.store.save(self.form)
        except Exception as error:
            QMessageBox.warning(self, "양식 저장", str(error))
            return
        self.accept()
