from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QHeaderView, QHBoxLayout, QListWidget,
    QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QStackedWidget,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from .forms import Field
from .engines import ENGINE_NAMES
from .recognition import COMPARISON_HEADERS, SUMMARY_STATUS_HEADERS, Report, align, comparison_rows, summary_sections
from .scans import read_scan
from .widgets import Canvas, action, label
from .workbook import export


class SummaryTable(QTableWidget):
    def __init__(self, headers, rows):
        super().__init__()
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.verticalHeader().setVisible(False)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setMinimumSectionSize(105)
        self.setColumnCount(len(headers))
        self.setHorizontalHeaderLabels(headers)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.setRowCount(len(rows))
        status_column = len(headers) - len(SUMMARY_STATUS_HEADERS)
        for column in range(status_column, len(headers)):
            self.horizontalHeaderItem(column).setBackground(QColor("#dfeae8"))
        for y, row in enumerate(rows):
            for x, value in enumerate(row):
                cell = QTableWidgetItem(str(value))
                if x:
                    cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if x >= status_column:
                    cell.setBackground(QColor("#edf4f2"))
                self.setItem(y, x, cell)
        self.setFixedHeight(header.sizeHint().height() + self.verticalHeader().length()
                            + self.horizontalScrollBar().sizeHint().height() + 14)
        self.divider = QFrame(self)
        self.divider.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.divider.setStyleSheet("background-color: #456a61; border: none;")
        self.divider.hide()

    def paintEvent(self, event):
        super().paintEvent(event)
        status_column = self.columnCount() - len(SUMMARY_STATUS_HEADERS)
        if not self.rowCount() or status_column < 1:
            self.divider.hide()
            return
        viewport = self.viewport().geometry()
        column_x = self.columnViewportPosition(status_column)
        last = self.rowCount() - 1
        bottom = min(viewport.height(), self.rowViewportPosition(last) + self.rowHeight(last))
        if not 0 < column_x < viewport.width() or bottom <= 0:
            self.divider.hide()
            return
        top = self.horizontalHeader().y()
        self.divider.setGeometry(viewport.x() + column_x - 1, top, 3, viewport.y() + bottom - top)
        self.divider.show()
        self.divider.raise_()


class Review(QWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.report: Report | None = None
        self.dirty = False
        self.summary_stale = False
        self.status = label("USB 스캔본 또는 웹캠 모드에서 집계를 실행하세요.", "muted")
        self.pages = QListWidget()
        self.pages.setMinimumWidth(205)
        self.only_pending = QCheckBox("검토 필요만")
        self.preview = Canvas()
        self.field = QComboBox()
        self.note = label("", "muted")
        self.options = QListWidget()
        self.raw = QPlainTextEdit()
        self.suggestion = QPlainTextEdit()
        for area in (self.raw, self.suggestion):
            area.setReadOnly(True)
        self.final = QPlainTextEdit()
        self.apply_suggestion = QPushButton("교정 제안으로 채우기")
        self.apply_suggestion.clicked.connect(lambda: self.final.setPlainText(self.suggestion.toPlainText()))
        text_area = QWidget()
        text_layout = QVBoxLayout(text_area)
        text_layout.setContentsMargins(0, 0, 0, 0)
        for title, area in [("OCR 원문", self.raw), ("교정 제안", self.suggestion), ("확정할 응답", self.final)]:
            text_layout.addWidget(label(title, "section"))
            text_layout.addWidget(area, 1)
        text_layout.addWidget(self.apply_suggestion)
        self.answers = QStackedWidget()
        self.answers.addWidget(self.options)
        self.answers.addWidget(text_area)
        self.confirm = action("이 응답 확정")
        self.confirm.clicked.connect(self.confirm_answer)

        sidebar = QWidget()
        left = QVBoxLayout(sidebar)
        left.addWidget(self.only_pending)
        left.addWidget(self.pages, 1)
        sidebar.setMinimumWidth(220)
        inspector = QWidget()
        editor = QVBoxLayout(inspector)
        editor.addWidget(label("응답 검토", "section"))
        editor.addWidget(self.field)
        editor.addWidget(self.note)
        editor.addWidget(self.answers, 1)
        editor.addWidget(self.confirm)
        inspector.setMinimumWidth(310)
        split = QSplitter()
        for pane in (sidebar, self.preview, inspector):
            split.addWidget(pane)
        split.setSizes([220, 590, 340])
        split.setStretchFactor(1, 1)

        self.summary = QScrollArea()
        self.summary.setWidgetResizable(True)
        self.summary.setFrameShape(QFrame.Shape.NoFrame)
        self.problems = QListWidget()
        self.views = QTabWidget()
        self.views.addTab(split, "페이지 검토")
        self.views.addTab(self.summary, "객관식 집계")
        self.views.addTab(self.problems, "처리 기록")
        self.comparison = QTableWidget(0, 8)
        self.comparison.setHorizontalHeaderLabels(COMPARISON_HEADERS)
        self.comparison.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.comparison.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.comparison_index = self.views.addTab(self.comparison, "엔진 비교")
        self.views.setTabVisible(self.comparison_index, False)
        self.views.currentChanged.connect(self.change_view)
        self.export_button = action("엑셀 저장")
        self.export_button.clicked.connect(self.save)
        top = QHBoxLayout()
        top.addWidget(self.status, 1)
        top.addWidget(self.export_button)
        layout = QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.views, 1)
        self.only_pending.toggled.connect(lambda _: self.page_list())
        self.pages.currentRowChanged.connect(self.load_page)
        self.field.currentIndexChanged.connect(self.load_answer)
        self.options.itemChanged.connect(self.change_choice)
        self.load_answer()
        self.export_button.setEnabled(False)

    def set_report(self, report: Report):
        self.report = report
        self.views.setTabVisible(self.comparison_index, report.comparing)
        self.dirty = True
        with QSignalBlocker(self.only_pending):
            self.only_pending.setChecked(any(page.pending for page in report.pages))
        self.page_list()
        self.problems.clear()
        self.problems.addItems([f"{issue.label}   {issue.message}" for issue in report.issues])
        self.problems.addItems([f"{page.scan.title}   {page.issue}" for page in report.pages if page.issue])
        if report.cancelled:
            self.problems.addItem("작업이 중지되었습니다. 처리된 페이지만 표시합니다.")
        has_choices = self.refresh_summary()
        if self.only_pending.isChecked() or (report.pages and not has_choices):
            self.views.setCurrentIndex(0)
        elif not report.pages and self.problems.count():
            self.views.setCurrentIndex(2)
        else:
            self.views.setCurrentIndex(1)
        self.export_button.setEnabled(True)
        self.changed.emit()

    def change_view(self, index: int) -> None:
        if self.report is None:
            return
        if index == 1 and self.summary_stale:
            self.refresh_summary()
        if index != self.comparison_index:
            return
        rows = comparison_rows(self.report)
        self.comparison.setRowCount(len(rows))
        for row, values in enumerate(rows):
            for column, value in enumerate(values):
                self.comparison.setItem(row, column, QTableWidgetItem(str(value)))

    def refresh_summary(self) -> bool:
        report = self.report
        sections = summary_sections(report)
        scrollbar = self.summary.verticalScrollBar()
        previous_scroll = scrollbar.value()
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(4, 5, 4, 5)
        layout.setSpacing(10)
        for headers, rows in sections:
            layout.addWidget(SummaryTable(headers, rows))
        layout.addStretch()
        self.summary.setWidget(content)
        scrollbar.setValue(previous_scroll)
        self.summary_stale = False
        self.update_report_status()
        return bool(sections)

    def update_report_status(self) -> None:
        report = self.report
        pending = sum(page.pending for page in report.pages)
        status = f"{report.form.name}   ·   처리 {len(report.pages)}쪽   ·   검토 필요 {pending}쪽"
        devices = "/".join(sorted({timing.device for timing in report.timings.values()}))
        if devices:
            status += f"   ·   {ENGINE_NAMES[report.engine]} ({devices})"
        if self.problems.count() or report.issues or any(page.issue for page in report.pages):
            status += "   ·   처리 기록 확인"
        self.status.setText(status)

    def page_list(self, keep: int | None = None):
        with QSignalBlocker(self.pages):
            self.pages.clear()
            if self.report:
                for index, page in enumerate(self.report.pages):
                    if not self.only_pending.isChecked() or page.pending:
                        item = QListWidgetItem(f"{'검토' if page.pending else '완료'}   {page.scan.title}")
                        item.setData(Qt.ItemDataRole.UserRole, index)
                        item.setToolTip(page.scan.title)
                        self.pages.addItem(item)
                        if index == keep:
                            self.pages.setCurrentItem(item)
            if self.pages.currentRow() < 0 and self.pages.count():
                self.pages.setCurrentRow(0)
        self.load_page()

    def page_index(self) -> int | None:
        item = self.pages.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def load_page(self, *_):
        index = self.page_index()
        self.preview.show_image(None)
        self.preview.setToolTip("")
        with QSignalBlocker(self.field):
            self.field.clear()
            if index is not None:
                report = self.report
                page = report.pages[index]
                for field, answer in zip(report.form.fields, page.answers):
                    self.field.addItem(f"{'검토 · ' if answer.pending else ''}{field.name}")
                pending = next((i for i, answer in enumerate(page.answers) if answer.pending), 0)
                self.field.setCurrentIndex(pending)
                try:
                    image = read_scan(page.scan)
                    if page.transform is not None:
                        image = align(image, page.transform, report.form)
                    self.preview.show_image(image)
                except Exception:
                    self.preview.setToolTip("원본을 열 수 없습니다. USB 연결 상태를 확인하세요.")
        self.load_answer()

    def load_answer(self, *_):
        number, index = self.page_index(), self.field.currentIndex()
        has_answer = number is not None and index >= 0
        self.confirm.setEnabled(has_answer)
        self.answers.setEnabled(has_answer)
        self.options.clear()
        self.preview.set_boxes([])
        if not has_answer:
            self.note.setText("")
            return
        field, page = self.report.form.fields[index], self.report.pages[number]
        answer = page.answers[index]
        note = answer.note or "응답을 확인한 뒤 확정할 수 있습니다."
        if page.transform is None and not page.issue:
            note += " 원본 위치를 직접 확인하세요."
        self.note.setText(note)
        if page.transform is not None:
            self.show_regions(field, answer.picks)
        if field.kind == "text":
            self.answers.setCurrentIndex(1)
            self.raw.setPlainText(answer.raw or "")
            self.suggestion.setPlainText(answer.suggestion or "")
            self.apply_suggestion.setEnabled(bool(answer.suggestion))
            self.final.setPlainText((answer.raw or "") if answer.pending else answer.final)
        else:
            self.answers.setCurrentIndex(0)
            for pos, option in enumerate(field.options):
                item = QListWidgetItem(option.name)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked if pos in answer.picks else Qt.CheckState.Unchecked)
                self.options.addItem(item)

    def show_regions(self, field: Field, picks: tuple[int, ...]) -> None:
        self.preview.set_boxes([(option.box, pos in picks) for pos, option in enumerate(field.options)])

    def checked_options(self) -> tuple[int, ...]:
        return tuple(pos for pos in range(self.options.count())
                     if self.options.item(pos).checkState() == Qt.CheckState.Checked)

    def change_choice(self, changed: QListWidgetItem) -> None:
        number, index = self.page_index(), self.field.currentIndex()
        if number is None or index < 0:
            return
        field = self.report.form.fields[index]
        checked = self.checked_options()
        if field.kind == "single" and checked:
            # Clicking one of several automatic candidates accepts that candidate.
            with QSignalBlocker(self.options):
                changed.setCheckState(Qt.CheckState.Checked)
                for row in checked:
                    item = self.options.item(row)
                    if item is not changed:
                        item.setCheckState(Qt.CheckState.Unchecked)
            checked = (self.options.row(changed),)
        if self.report.pages[number].transform is not None:
            self.show_regions(field, checked)

    def confirm_answer(self):
        number, index = self.page_index(), self.field.currentIndex()
        if number is None or index < 0:
            return
        page = self.report.pages[number]
        field = self.report.form.fields[index]
        answer = page.answers[index]
        if field.kind == "text":
            answer.final = self.final.toPlainText().strip()
        else:
            picks = self.checked_options()
            if field.kind == "single" and len(picks) > 1:
                QMessageBox.information(self, "응답 확인", "선택지는 한 개만 남겨 주세요.")
                return
            answer.picks = picks
        answer.pending = False
        answer.note = "수동 확인"
        self.dirty = True
        self.summary_stale = True
        if self.only_pending.isChecked() and not page.pending:
            row = self.pages.currentRow()
            with QSignalBlocker(self.pages):
                self.pages.takeItem(row)
                self.pages.setCurrentRow(min(row, self.pages.count() - 1))
            self.load_page()
        else:
            self.pages.currentItem().setText(f"{'검토' if page.pending else '완료'}   {page.scan.title}")
            pending = next((pos for pos, item in enumerate(page.answers) if item.pending), index)
            with QSignalBlocker(self.field):
                self.field.setItemText(index, field.name)
                self.field.setCurrentIndex(pending)
            self.load_answer()
        self.update_report_status()
        self.changed.emit()

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, "집계 결과 저장", "설문지 집계.xlsx", "Excel (*.xlsx)")
        if not path:
            return
        destination = Path(path)
        if destination.suffix.lower() != ".xlsx":
            destination = destination.with_suffix(".xlsx")
        try:
            export(destination, self.report)
        except Exception as error:
            QMessageBox.warning(self, "엑셀 저장", str(error))
            return
        self.dirty = False
        self.changed.emit()
        QMessageBox.information(self, "엑셀 저장", str(destination))
