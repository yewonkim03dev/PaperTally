from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

from .recognition import SUMMARY_STATUS_HEADERS, Report, summary_table, totals


def export(path: Path, report: Report) -> None:
    book = Workbook()
    compact = book.active
    compact.title = "객관식 요약"
    headers, rows = summary_table(report)
    compact.append(headers)
    for row in rows:
        compact.append(row)
    summary = book.create_sheet("객관식 집계")
    summary.append(["양식", "문항", "선택지", "건수", "유효 응답 비율", "유효 응답", "무응답", "검토 필요"])
    detail = book.create_sheet("페이지별 응답")
    detail.append(["파일", "쪽", "문항", "상태", "응답", "OCR 원문", "교정 제안", "확인 사항"])
    issues = book.create_sheet("처리 상태")
    issues.append(["파일", "쪽", "내용"])
    for issue in report.issues:
        issues.append([issue.label, None, issue.message])
    if report.cancelled:
        issues.append(["작업 중지", None, f"처리한 {len(report.pages)}쪽까지만 포함했습니다."])
    for page in report.pages:
        if page.issue:
            issues.append([page.scan.label, page.scan.page + 1, page.issue])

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
            detail.append([
                page.scan.label, page.scan.page + 1, field.name, state,
                value if not answer.pending else None, answer.raw, answer.suggestion, answer.note,
            ])
        if field.kind != "text":
            counts, valid, blank, pending = totals(report, index)
            for option, count in zip(field.options, counts):
                summary.append([
                    report.form.name, field.name, option.name, count,
                    count / valid if valid else None, valid, blank, pending,
                ])
                summary.cell(summary.max_row, 5).number_format = "0.0%"

    compact_widths = [36, *(max(12, len(heading) * 2 + 3) for heading in headers[1:])]
    for sheet, widths in [(compact, compact_widths), (summary, (24, 30, 20, 11, 17, 12, 12, 12)),
                          (detail, (35, 8, 27, 15, 45, 45, 45, 55)),
                          (issues, (40, 8, 75))]:
        sheet.freeze_panes = "A2"
        sheet.auto_filter.ref = sheet.dimensions
        for cell, width in zip(sheet[1], widths):
            cell.data_type = "s"
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="234F48")
            sheet.column_dimensions[cell.column_letter].width = width
        for row in sheet.iter_rows(min_row=2):
            for cell in row:
                if isinstance(cell.value, str):
                    cell.data_type = "s"
                    cell.alignment = Alignment(vertical="top", wrap_text=True)

    first_status = len(headers) - len(SUMMARY_STATUS_HEADERS) + 1
    divider = Border(left=Side(style="medium", color="456A61"))
    for status_row in compact.iter_rows(min_col=first_status):
        status_row[0].border = divider
        fill = "3D615C" if status_row[0].row == 1 else "EDF4F2"
        for cell in status_row:
            cell.fill = PatternFill("solid", fgColor=fill)

    with NamedTemporaryFile(dir=path.parent, suffix=".xlsx", delete=False) as handle:
        temporary = Path(handle.name)
    try:
        book.save(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
