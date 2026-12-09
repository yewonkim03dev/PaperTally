from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QListWidget, QListWidgetItem,
    QMessageBox, QPlainTextEdit, QPushButton, QSplitter, QStackedWidget, QVBoxLayout, QWidget,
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


def shortcut_text(key: str) -> str:
    return QKeySequence(key).toString(QKeySequence.SequenceFormat.NativeText).replace("Return", "Enter")


class QuickReviewHelp(QDialog):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("빠른 검토 도움말")
        self.setStyleSheet("""
            QFrame[shortcutGroup="true"] { background: #fff; border: 1px solid #d4e2db; border-radius: 8px; }
            QLabel[role="shortcut"] {
                background: #edf3ef; color: #24574c; border: 1px solid #d4e2db;
                border-radius: 5px; padding: 3px 7px; font-weight: 650;
            }
        """)
        body = QVBoxLayout(self)
        body.setContentsMargins(24, 22, 24, 18)
        body.setSpacing(12)
        body.addWidget(label("빠른 검토 단축키", "heading"))
        body.addWidget(label("‘검토 필요만’을 켜면 방향키로 검토가 필요한 응답 사이를 이동합니다.", "muted"))
        groups = QGridLayout()
        groups.setSpacing(12)
        groups.setColumnStretch(0, 1)
        groups.setColumnStretch(1, 1)
        groups.addWidget(self.group("응답 입력 및 확정", [
            (("1–9",), "선택지 선택"),
            (("0",), "무응답으로 지우기"),
            (("Return",), "확정하고 다음 문항으로 이동"),
            (("Ctrl+Return",), "주관식 응답 확정"),
            (("Shift+Return",), "페이지 응답 일괄 확정"),
        ]), 0, 0)
        groups.addWidget(self.group("이동", [
            (("Up", "Down"), "이전·다음 문항"),
            (("Left", "Right"), "이전·다음 페이지"),
            (("Tab",), "다음 검토 필요 문항"),
            (("Shift+Tab",), "이전 검토 필요 문항"),
        ]), 0, 1)
        groups.addWidget(self.group("보기 및 도움말", [
            (("Space",), "문항 확대와 전체 페이지 전환"),
            (("F1",), "단축키 도움말 열기"),
        ]), 1, 0)
        groups.addWidget(self.group("수정 및 저장", [
            (("Ctrl+Z",), "실행 취소"),
            (("Ctrl+Shift+Z", "Ctrl+Y"), "다시 실행"),
            (("Ctrl+S",), "엑셀 저장"),
        ]), 1, 1)
        body.addLayout(groups)
        foot = QHBoxLayout()
        foot.addStretch()
        close = action("닫기")
        close.setDefault(True)
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        body.addLayout(foot)

    @staticmethod
    def group(title, rows) -> QFrame:
        panel = QFrame()
        panel.setProperty("shortcutGroup", True)
        grid = QGridLayout(panel)
        grid.setContentsMargins(14, 12, 14, 12)
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(7)
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(len(rows) + 1, 1)
        grid.addWidget(label(title, "section"), 0, 0, 1, 2)
        for index, (keys, description) in enumerate(rows, 1):
            keycaps = QHBoxLayout()
            keycaps.setSpacing(4)
            for key in keys:
                name = shortcut_text(key) if key != "1–9" else key
                cap = label(name, "shortcut")
                cap.setWordWrap(False)
                cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
                keycaps.addWidget(cap)
            keycaps.addStretch()
            grid.addLayout(keycaps, index, 0)
            detail = label(description)
            detail.setWordWrap(False)
            grid.addWidget(detail, index, 1)
        return panel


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
        self.confirm = action(f"{shortcut_text('Return')} · 응답 확정")
        self.confirm.clicked.connect(self.submit)
        self.batch = QPushButton("이 페이지 일괄 확정…")
        self.batch.clicked.connect(self.submit_page)
        self.prev_pending = QPushButton("이전 검토")
        self.prev_pending.clicked.connect(lambda: self.move_pending(-1))
        self.next_pending = QPushButton("다음 검토")
        self.next_pending.clicked.connect(lambda: self.move_pending(1))
        self.only_pending = QCheckBox("검토 필요만")
        self.only_pending.setChecked(True)
        self.only_pending.toggled.connect(self.activate)
        help_button = QPushButton("F1 · 단축키")
        help_button.clicked.connect(self.help)
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.progress, 1)
        toolbar.addWidget(self.only_pending)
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
        self.position = position
        self.position = self.filtered_position()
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
        position = self.filtered_position()
        if position != self.position:
            self.enter_position(position)
            return
        self.render()
        self.setFocus()

    def filtered_position(self) -> Position | None:
        if self.only_pending.isChecked():
            return self.position if self.position in self.remaining else self.pending_position(1)
        if self.report and self.report.pages and self.report.form.fields:
            return self.position or (0, 0)
        return None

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
            finished = reporting and self.only_pending.isChecked() and bool(self.report.pages)
            self.title.setText("검토가 끝났습니다." if finished else "")
            self.note.setText("모든 응답을 보려면 ‘검토 필요만’ 체크를 해제하세요." if finished else "")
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
        confirm_key = shortcut_text("Ctrl+Return" if handwriting else "Return")
        self.confirm.setText(f"{confirm_key} · 응답 확정")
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

    def pending_position(self, step: int) -> Position | None:
        if not self.remaining:
            return None
        start = self.indices.get(self.position, -1 if step > 0 else 0)
        for offset in range(1, len(self.queue) + 1):
            key = self.queue[(start + step * offset) % len(self.queue)]
            if key in self.remaining:
                return key
        return None

    def move_pending(self, step: int):
        position = self.pending_position(step)
        if position is not None:
            self.enter_position(position)

    def move_axis(self, vertical: bool, delta: int):
        if self.position is None:
            return
        page, field = self.position
        pages, fields = len(self.report.pages), len(self.report.form.fields)
        if self.only_pending.isChecked():
            if vertical:
                for target in range(field + delta, fields if delta > 0 else -1, delta):
                    if (page, target) in self.remaining:
                        self.enter_position((page, target))
                        return
            else:
                for target in range(page + delta, pages if delta > 0 else -1, delta):
                    if (target, field) in self.remaining:
                        self.enter_position((target, field))
                        return
                    destination = next(((target, index) for index in range(fields)
                                        if (target, index) in self.remaining), None)
                    if destination is not None:
                        self.enter_position(destination)
                        return
            return
        if vertical:
            field = max(0, min(fields - 1, field + delta))
        else:
            page = max(0, min(pages - 1, page + delta))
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
            self.after_confirm(next_page=True)

    def after_confirm(self, *, next_page: bool = False):
        if self.only_pending.isChecked():
            self.enter_position(self.pending_position(1))
            return
        page, field = self.position
        if not next_page and field + 1 < len(self.report.form.fields):
            self.enter_position((page, field + 1))
        elif page + 1 < len(self.report.pages):
            self.enter_position((page + 1, 0))
        else:
            self.enter_position(self.position)

    def undo_or_redo(self, redo: bool):
        pos = self.position
        undo, repeat = (self.draft_redo, self.draft_undo) if redo else (self.draft_undo, self.draft_redo)
        if pos is not None and undo.get(pos):
            repeat.setdefault(pos, []).append(self.value(pos))
            self.update_choices(undo[pos].pop(), track=False)
            return
        changed = self.owner.undo_change(redo=redo)
        if changed is not None:
            self.position = changed
            self.enter_position(self.filtered_position())

    def help(self):
        dialog = QuickReviewHelp(self)
        dialog.exec()
        dialog.deleteLater()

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
            if watched is self.only_pending:
                return False
            callback = self.toggle_zoom
        else:
            return False
        event.accept()
        if event.type() == QEvent.Type.KeyPress:
            callback()
        return True
