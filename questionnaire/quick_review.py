from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QStackedWidget, QVBoxLayout, QWidget,
)

from .engines import ENGINE_NAMES
from .recognition import MODEL_DISAGREEMENT, Answer, PageResult, Report
from .review_store import Position
from .widgets import Canvas, action, label

if TYPE_CHECKING:
    from .review import Review


def disagrees(page: PageResult, field: int) -> bool:
    picks = {engine[field][0] for engine in page.predictions.values() if field in engine}
    return page.answers[field].note == MODEL_DISAGREEMENT or len(picks) > 1


def review_queue(report: Report) -> list[Position]:
    pages = []
    for index, page in enumerate(report.pages):
        disputed, regular = [], []
        for field, answer in enumerate(page.answers):
            if answer.pending:
                (disputed if disagrees(page, field) else regular).append((index, field))
        if disputed or regular:
            pages.append((not disputed, disputed + regular))
    return [position for _, group in sorted(pages) for position in group]


class QuickPreview(Canvas):
    def __init__(self):
        super().__init__()
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.region = QRectF()
        self.factor = 1.0

    def fit(self):
        self.fitted = True
        self.resetTransform()
        bounds = self.surface.sceneRect()
        if bounds.isEmpty():
            return
        area = self.region.intersected(bounds)
        self.fit_region(area if not area.isEmpty() else bounds, self.factor)

    def focus_boxes(self, boxes) -> None:
        area = QRectF()
        for box in boxes:
            area = area.united(QRectF(box.x, box.y, box.width, box.height))
        margin = max(12, min(64, area.height() * 0.6))
        self.region = area.adjusted(-margin, -margin, margin, margin) if boxes else QRectF()
        self.fit()

    def wheelEvent(self, event):
        factor = 1.17 if event.angleDelta().y() > 0 else 1 / 1.17
        self.factor = max(0.65, min(5.0, self.factor * factor))
        self.fit()
        event.accept()


class QuickReview(QWidget):
    def __init__(self, owner: Review):
        super().__init__(owner)
        self.owner = owner
        self.report: Report | None = None
        self.queue: list[Position] = []
        self.indices: dict[Position, int] = {}
        self.remaining: set[Position] = set()
        self.position: Position | None = None
        self.visible_page: int | None = None
        self.zoomed = True
        self.cache = OrderedDict()
        self.drafts: dict[Position, tuple[int, ...] | str] = {}
        self.draft_undo: dict[Position, list[tuple[int, ...]]] = {}
        self.draft_redo: dict[Position, list[tuple[int, ...]]] = {}
        self.prefetch = QTimer(self, singleShot=True)
        self.prefetch.timeout.connect(self.preload)
        self.preview = QuickPreview()
        self.progress = label("집계 후 검토할 문항이 표시됩니다.", "section")
        self.title = label("", "heading")
        self.note = label("", "muted")
        self.options = QListWidget()
        self.options.itemChanged.connect(self.change_option)
        self.text = QPlainTextEdit()
        self.text.textChanged.connect(self.change_text)
        self.input = QStackedWidget()
        self.input.addWidget(self.options)
        self.input.addWidget(self.text)
        self.blank = QPushButton("0 · 무응답")
        self.blank.clicked.connect(lambda: self.choose(0))
        self.zoom = QPushButton("Space · 확대 전환")
        self.zoom.clicked.connect(self.toggle_zoom)
        self.confirm = action("Enter · 응답 확정")
        self.confirm.clicked.connect(self.submit)
        self.batch = QPushButton("이 페이지 일괄 확정…")
        self.batch.clicked.connect(self.submit_page)
        self.prev_pending = QPushButton("이전 검토")
        self.prev_pending.clicked.connect(lambda: self.move_pending(-1))
        self.next_pending = QPushButton("다음 검토")
        self.next_pending.clicked.connect(lambda: self.move_pending(1))
        help_button = QPushButton("F1 · 단축키")
        help_button.clicked.connect(self.help)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.progress, 1)
        toolbar.addWidget(self.prev_pending)
        toolbar.addWidget(self.next_pending)
        toolbar.addWidget(help_button)
        inspector = QWidget()
        inspector.setMinimumWidth(290)
        side = QVBoxLayout(inspector)
        side.addWidget(self.title)
        side.addWidget(self.note)
        side.addWidget(self.input, 1)
        buttons = QHBoxLayout()
        buttons.addWidget(self.blank)
        buttons.addWidget(self.zoom)
        side.addLayout(buttons)
        side.addWidget(self.confirm)
        side.addWidget(self.batch)
        split = QSplitter()
        split.addWidget(self.preview)
        split.addWidget(inspector)
        split.setStretchFactor(0, 1)
        split.setSizes([650, 350])
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(split, 1)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.render()
        QApplication.instance().installEventFilter(self)

    def set_report(self, report: Report, queue: list[Position], position: Position | None, zoom: float, drafts):
        self.prefetch.stop()
        self.report, self.queue = report, queue
        self.indices = {pos: index for index, pos in enumerate(queue)}
        self.remaining = {pos for pos in queue if self.answer(pos).pending}
        self.position = position or next((pos for pos in queue if pos in self.remaining), None)
        self.visible_page = None
        self.cache.clear()
        self.drafts = drafts
        self.draft_undo.clear()
        self.draft_redo.clear()
        self.zoomed = zoom > 0
        self.preview.factor = abs(zoom) or 1.0
        if self.isVisible():
            self.render()

    def activate(self):
        self.render()
        self.setFocus()

    def answer(self, pos: Position) -> Answer:
        return self.report.pages[pos[0]].answers[pos[1]]

    def value(self, pos: Position) -> tuple[int, ...] | str:
        if pos in self.drafts:
            return self.drafts[pos]
        answer = self.answer(pos)
        if self.report.form.fields[pos[1]].kind == "text":
            return (answer.raw or "") if answer.pending else answer.final
        return answer.picks

    def cached_image(self, page: int):
        if page not in self.cache:
            try:
                self.cache[page] = self.owner.source_image(page)
            except Exception:
                return None
        self.cache.move_to_end(page)
        while len(self.cache) > 3:
            self.cache.popitem(last=False)
        return self.cache[page]

    def preload(self):
        if not self.isVisible() or self.position is None:
            return
        candidates = {self.position[0]}
        start = self.indices.get(self.position, -1)
        for offset in range(1, len(self.queue) + 1):
            pos = self.queue[(start + offset) % len(self.queue)]
            if pos in self.remaining and pos[0] not in candidates:
                candidates.add(pos[0])
                self.cached_image(pos[0])
                if len(candidates) == 3:
                    break

    def render(self):
        pos = self.position
        reporting = self.report is not None
        selectable = pos is not None
        self.prev_pending.setEnabled(bool(self.remaining))
        self.next_pending.setEnabled(bool(self.remaining))
        for widget in (self.input, self.blank, self.zoom, self.confirm, self.batch):
            widget.setEnabled(selectable)
        if reporting:
            self.progress.setText(f"{len(self.queue) - len(self.remaining)} / {len(self.queue)} 완료")
        if not selectable:
            self.preview.show_image(None)
            self.visible_page = None
            self.title.setText("검토가 끝났습니다." if reporting else "")
            self.note.setText("")
            return
        page_index, field_index = pos
        field = self.report.form.fields[field_index]
        page = self.report.pages[page_index]
        answer = self.answer(pos)
        if self.visible_page != page_index:
            self.preview.region = QRectF()
            self.preview.show_image(self.cached_image(page_index))
            self.visible_page = page_index
            self.prefetch.start(80)
        self.title.setText(f"페이지 {page_index + 1} · {field.name}")
        reason = answer.note or ("검토 필요" if answer.pending else "확정된 응답")
        if self.preview.surface.sceneRect().isEmpty():
            reason += "\n원본을 열 수 없습니다. 스캔 폴더 연결을 확인하세요."
        if answer.pending and page.predictions:
            evidence = []
            for key, values in page.predictions.items():
                if field_index in values:
                    picks, uncertain = values[field_index]
                    names = ", ".join(field.options[index].name for index in picks) or "표시 없음"
                    evidence.append(f"{ENGINE_NAMES.get(key, key)} · {names}{' (검토)' if uncertain else ''}")
            if evidence:
                reason += "\n" + "\n".join(evidence)
        self.note.setText(reason)
        value = self.value(pos)
        handwriting = field.kind == "text"
        self.input.setCurrentIndex(1 if handwriting else 0)
        self.blank.setEnabled(not handwriting)
        self.confirm.setText("Ctrl+Enter · 응답 확정" if handwriting else "Enter · 응답 확정")
        if handwriting:
            with QSignalBlocker(self.text):
                self.text.setPlainText(value)
        else:
            with QSignalBlocker(self.options):
                self.options.clear()
                for index, option in enumerate(field.options):
                    item = QListWidgetItem(f"{index + 1}   {option.name}")
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                    item.setCheckState(Qt.CheckState.Checked if index in value else Qt.CheckState.Unchecked)
                    self.options.addItem(item)
        self.show_marks()
        self.apply_zoom()

    def show_marks(self):
        field = self.report.form.fields[self.position[1]]
        page = self.report.pages[self.position[0]]
        value = self.value(self.position)
        self.preview.set_boxes([(option.box, field.kind != "text" and index in value)
                                for index, option in enumerate(field.options)] if page.transform is not None else [])

    def apply_zoom(self):
        field = self.report.form.fields[self.position[1]]
        page = self.report.pages[self.position[0]]
        boxes = [option.box for option in field.options] if self.zoomed and page.transform is not None else []
        self.preview.focus_boxes(boxes)

    def toggle_zoom(self):
        if self.position is not None:
            self.zoomed = not self.zoomed
            self.apply_zoom()
            self.owner.save_quick_position()

    def change_text(self):
        if self.position is not None:
            self.drafts[self.position] = self.text.toPlainText()
            self.owner.request_quick_save()

    def change_option(self, item: QListWidgetItem):
        field = self.report.form.fields[self.position[1]]
        checked = tuple(index for index in range(self.options.count())
                        if self.options.item(index).checkState() == Qt.CheckState.Checked)
        if field.kind == "single" and checked:
            checked = (self.options.row(item),)
        self.update_choices(checked)

    def update_choices(self, value: tuple[int, ...], *, track=True):
        pos = self.position
        current = self.value(pos)
        if track and value != current:
            self.draft_undo.setdefault(pos, []).append(current)
            self.draft_redo.pop(pos, None)
        self.drafts[pos] = value
        self.owner.request_quick_save()
        with QSignalBlocker(self.options):
            for index in range(self.options.count()):
                self.options.item(index).setCheckState(Qt.CheckState.Checked if index in value else Qt.CheckState.Unchecked)
        self.show_marks()

    def choose(self, number: int):
        if self.position is None:
            return
        field = self.report.form.fields[self.position[1]]
        if field.kind == "text" or number > len(field.options):
            return
        if number == 0:
            self.update_choices(())
        elif field.kind == "single":
            self.update_choices((number - 1,))
        else:
            self.update_choices(tuple(sorted(set(self.value(self.position)) ^ {number - 1})))

    def enter_position(self, position: Position | None):
        self.position = position
        self.render()
        self.setFocus()
        self.owner.save_quick_position()

    def move_pending(self, step: int):
        if not self.remaining:
            return
        start = self.indices.get(self.position, -1 if step > 0 else 0)
        for offset in range(1, len(self.queue) + 1):
            key = self.queue[(start + step * offset) % len(self.queue)]
            if key in self.remaining:
                self.enter_position(key)
                return

    def move_axis(self, vertical: bool, delta: int):
        if self.position is None:
            if self.report and self.report.pages and self.report.form.fields:
                self.enter_position((0, 0))
            return
        page, field = self.position
        if vertical:
            field = max(0, min(len(self.report.form.fields) - 1, field + delta))
        else:
            page = max(0, min(len(self.report.pages) - 1, page + delta))
        self.enter_position((page, field))

    def confirmed(self, pos: Position) -> Answer | None:
        field = self.report.form.fields[pos[1]]
        value = self.value(pos)
        if field.kind == "text":
            return replace(self.answer(pos), final=value.strip(), pending=False, note="수동 확인")
        if field.kind == "single" and len(value) > 1:
            return None
        return replace(self.answer(pos), picks=value, pending=False, note="수동 확인")

    def answers_changed(self, positions):
        for pos in positions:
            if pos in self.indices:
                if self.answer(pos).pending:
                    self.remaining.add(pos)
                else:
                    self.remaining.discard(pos)
            self.drafts.pop(pos, None)
            self.draft_undo.pop(pos, None)
            self.draft_redo.pop(pos, None)

    def submit(self):
        if self.position is None:
            return
        new_answer = self.confirmed(self.position)
        if new_answer is None:
            QMessageBox.information(self, "응답 확인", "번호를 눌러 선택지 한 개를 고르거나 0으로 무응답을 선택하세요.")
            return
        if self.owner.commit_changes({self.position: new_answer}):
            self.after_confirm()

    def submit_page(self):
        if self.position is None:
            return
        page = self.position[0]
        updates, lines = {}, []
        for index, (field, answer) in enumerate(zip(self.report.form.fields, self.report.pages[page].answers)):
            if not answer.pending:
                continue
            value = self.confirmed((page, index))
            if value is None:
                lines.append(f"{field.name} · 선택지 직접 확인")
                continue
            text = value.final if field.kind == "text" else ", ".join(field.options[pick].name for pick in value.picks)
            lines.append(f"{field.name} · {text or '무응답'}")
            updates[page, index] = value
        if not updates:
            QMessageBox.information(self, "일괄 확정", "일괄 확정할 미확정 응답이 없습니다. 복수 후보는 문항에서 직접 고르세요.")
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("페이지 응답 일괄 확정")
        dialog.setText(f"페이지 {page + 1}의 다음 응답 {len(updates)}개를 확정할까요?")
        dialog.setDetailedText("\n".join(lines))
        dialog.setInformativeText("\n".join(lines[:8]) + ("\n나머지 문항은 세부 정보를 확인하세요." if len(lines) > 8 else ""))
        dialog.setTextFormat(Qt.TextFormat.PlainText)
        dialog.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(QMessageBox.StandardButton.Cancel)
        if dialog.exec() == QMessageBox.StandardButton.Yes.value and self.owner.commit_changes(updates):
            self.after_confirm()

    def after_confirm(self):
        if self.remaining:
            self.move_pending(1)
        else:
            self.enter_position(None)

    def undo_or_redo(self, redo: bool):
        pos = self.position
        undo, repeat = (self.draft_redo, self.draft_undo) if redo else (self.draft_undo, self.draft_redo)
        if pos is not None and undo.get(pos):
            repeat.setdefault(pos, []).append(self.value(pos))
            self.update_choices(undo[pos].pop(), track=False)
            return
        changed = self.owner.undo_change(redo=redo)
        if changed is not None:
            self.enter_position(changed)

    def help(self):
        QMessageBox.information(self, "빠른 검토 단축키", "\n".join((
            "1–9 선택지 선택 · 0 무응답", "Enter 확정 후 다음 검토 · Shift+Enter 페이지 일괄 확정",
            "↑/↓ 문항 이동 · ←/→ 페이지 이동", "Tab/Shift+Tab 다음/이전 검토", "Space 원본 확대 전환",
            "Ctrl+Z 실행 취소 · Ctrl+Shift+Z 또는 Ctrl+Y 다시 실행", "Ctrl+S 엑셀 저장 · F1 도움말",
            "주관식은 일반 키로 입력하고 Ctrl+Enter로 확정합니다.",
        )))

    def eventFilter(self, watched, event):
        if (event.type() not in (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride) or not self.isVisible()
                or not isinstance(watched, QWidget) or watched.window() != self.window()
                or (watched is not self and not self.isAncestorOf(watched))):
            return False
        key, modifiers = event.key(), event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        shift, ctrl = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier
        no_modifier = Qt.KeyboardModifier.NoModifier
        enter = key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
        editing_text = watched is self.text or self.text.isAncestorOf(watched)
        if key == Qt.Key.Key_F1 and modifiers == no_modifier:
            callback = self.help
        elif key == Qt.Key.Key_S and modifiers == ctrl and self.report is not None:
            callback = self.owner.save
        elif enter and modifiers == ctrl and editing_text:
            callback = self.submit
        elif editing_text:
            return False
        elif key == Qt.Key.Key_Z and modifiers in (ctrl, ctrl | shift):
            callback = partial(self.undo_or_redo, modifiers == (ctrl | shift))
        elif key == Qt.Key.Key_Y and modifiers == ctrl:
            callback = partial(self.undo_or_redo, True)
        elif enter and modifiers in (no_modifier, shift):
            callback = self.submit_page if modifiers == shift else self.submit
        elif key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab) and modifiers in (no_modifier, shift):
            callback = partial(self.move_pending, -1 if key == Qt.Key.Key_Backtab or modifiers == shift else 1)
        elif modifiers == no_modifier and Qt.Key.Key_0 <= key <= Qt.Key.Key_9:
            callback = partial(self.choose, key - Qt.Key.Key_0)
        elif modifiers == no_modifier and key in (Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Left, Qt.Key.Key_Right):
            callback = partial(self.move_axis, key in (Qt.Key.Key_Up, Qt.Key.Key_Down),
                               -1 if key in (Qt.Key.Key_Up, Qt.Key.Key_Left) else 1)
        elif modifiers == no_modifier and key == Qt.Key.Key_Space:
            callback = self.toggle_zoom
        else:
            return False
        event.accept()
        if event.type() == QEvent.Type.KeyPress:
            callback()
        return True
