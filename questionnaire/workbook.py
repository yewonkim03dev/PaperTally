from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .recognition import (
    COMPARISON_HEADERS, SUMMARY_STATUS_HEADERS, Report, comparison_rows, summary_sections, totals,
)

EXCEL_MAX_ROWS = 1_048_576
HEADER_FONT = Font(bold=True, color="FFFFFF")
HEADER_FILL = PatternFill("solid", fgColor="234F48")
STATUS_HEADER_FILL = PatternFill("solid", fgColor="3D615C")
STATUS_FILL = PatternFill("solid", fgColor="EDF4F2")
WRAPPED = Alignment(vertical="top", wrap_text=True)
DIVIDER = Border(left=Side(style="medium", color="456A61"))


def cell_for(sheet, value):
    cell = WriteOnlyCell(sheet, value=value)
    if isinstance(value, str):
        cell.data_type = "s"
        cell.alignment = WRAPPED
    return cell


def write_compact_summary(sheet, report: Report) -> None:
    sections = summary_sections(report) or [(["문항", *SUMMARY_STATUS_HEADERS], [])]
    for headers, _ in sections:
        for index, header in enumerate(headers, 1):
            dimension = sheet.column_dimensions[get_column_letter(index)]
            dimension.width = max(dimension.width, 36 if index == 1 else len(header) * 2 + 3)
    if len(sections) == 1:
        sheet.freeze_panes = "A2"
        headers, rows = sections[0]
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{1 + len(rows)}"
    for section, (headers, rows) in enumerate(sections):
        if section:
            sheet.append([])
        first_status = len(headers) - len(SUMMARY_STATUS_HEADERS)
        for row_index, values in enumerate([headers, *rows]):
            cells = []
            for column, value in enumerate(values):
                cell = cell_for(sheet, value)
                if row_index == 0:
                    cell.font = HEADER_FONT
                    cell.fill = STATUS_HEADER_FILL if column >= first_status else HEADER_FILL
                elif column >= first_status:
                    cell.fill = STATUS_FILL
                if column == first_status:
                    cell.border = DIVIDER
                cells.append(cell)
            sheet.append(cells)


def write_rows(book, name: str, headers, widths, rows: Iterable, percentage_column: int | None = None):
    def new_sheet(index):
        sheet = book.create_sheet(name if index == 1 else f"{name} {index}")
        sheet.freeze_panes = "A2"
        for column, width in enumerate(widths, 1):
            sheet.column_dimensions[get_column_letter(column)].width = width
        cells = [cell_for(sheet, value) for value in headers]
        for cell in cells:
            cell.font, cell.fill = HEADER_FONT, HEADER_FILL
        sheet.append(cells)
        return sheet

    def close_sheet(sheet, row_count):
        sheet.auto_filter.ref = f"A1:{get_column_letter(len(headers))}{row_count}"
        sheet.close()

    part, count = 1, 1
    sheet = new_sheet(part)
    for values in rows:
        if count == EXCEL_MAX_ROWS:
            close_sheet(sheet, count)
            part += 1
            sheet = new_sheet(part)
            count = 1
        cells = [cell_for(sheet, value) for value in values]
        if percentage_column is not None:
            cells[percentage_column].number_format = "0.0%"
        sheet.append(cells)
        count += 1
    close_sheet(sheet, count)


def summaries(report: Report):
    for index, field in enumerate(report.form.fields):
        if field.kind == "text":
            continue
        counts, valid, blank, pending = totals(report, index)
        for option, count in zip(field.options, counts):
            yield [report.form.name, field.name, option.name, count, count / valid if valid else None, valid, blank, pending]


def responses(report: Report):
    for index, field in enumerate(report.form.fields):
        for page in report.pages:
            answer = page.answers[index]
            if answer.pending:
                state = "검토 필요"
            elif answer.picks or answer.final:
                state = "응답"
            else:
                state = "무응답"
            value = answer.final if field.kind == "text" else ", ".join(
                field.options[pick].name for pick in answer.picks
            )
            yield [page.scan.label, page.scan.page + 1, field.name, state,
                   value if not answer.pending else None, answer.raw, answer.suggestion, answer.note]


def processing_issues(report: Report):
    for issue in report.issues:
        yield [issue.label, None, issue.message]
    if report.cancelled:
        yield ["작업 중지", None, f"처리한 {len(report.pages)}쪽까지만 포함했습니다."]
    for page in report.pages:
        if page.issue:
            yield [page.scan.label, page.scan.page + 1, page.issue]


def export(path: Path, report: Report) -> None:
    book = Workbook(write_only=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        write_compact_summary(book.create_sheet("객관식 요약"), report)
        write_rows(book, "객관식 집계",
                   ["양식", "문항", "선택지", "건수", "유효 응답 비율", "유효 응답", "무응답", "검토 필요"],
                   (24, 30, 20, 11, 17, 12, 12, 12), summaries(report), percentage_column=4)
        write_rows(book, "페이지별 응답", ["파일", "쪽", "문항", "상태", "응답", "OCR 원문", "교정 제안", "확인 사항"],
                   (35, 8, 27, 15, 45, 45, 45, 55), responses(report))
        write_rows(book, "처리 상태", ["파일", "쪽", "내용"], (40, 8, 75), processing_issues(report))
        if report.comparing:
            write_rows(book, "엔진 비교", COMPARISON_HEADERS, (20, 12, 12, 14, 14, 24, 24, 16), comparison_rows(report))
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        book.close()
        temporary.unlink(missing_ok=True)
