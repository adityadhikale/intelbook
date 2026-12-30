"""Draws a report as an Excel workbook (PLAN.md M10, §20.7): values only, no formulas, sheets and
structure protected. One sheet per section. Pure: data in, bytes out."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.protection import WorkbookProtection
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet

from app.reports.content import (
    AUTHOR,
    DRAFT_NOTE,
    Figures,
    Foreign,
    Kind,
    Paragraph,
    Report,
    Section,
    Table,
    Value,
    clean,
    day,
    shown,
)
from app.template.writer import with_app_properties

NAVY = "0B1B3A"
TITLE = Font(name="Calibri", bold=True, size=16, color=NAVY)
HEADING = Font(name="Calibri", bold=True, size=12, color=NAVY)
BOLD = Font(name="Calibri", bold=True, color=NAVY)
MUTED = Font(name="Calibri", size=9, color="5B6472")
ALERT = Font(name="Calibri", bold=True, color="9A3412")
SHADE = PatternFill("solid", fgColor="F3F5F8")
BELOW = Border(bottom=Side(style="thin", color="D5DAE1"))
ABOVE = Border(top=Side(style="medium", color=NAVY))
WRAP = Alignment(vertical="top", wrap_text=True)
RIGHT = Alignment(vertical="top", horizontal="right")
# Excel shows at most two conditions, so lakh and crore grouping is for amounts above zero.
FORMATS: dict[Kind, str] = {
    "text": "@",
    "money": r"[>=10000000]##\,##\,##\,##0.00;[>=100000]##\,##\,##0.00;#,##0.00",
    "percent": '0.00"%"',
    "quantity": "#,##0.####",
    "date": "dd-mmm-yyyy",
}
SHEET_NAMES = {
    "cover": "Cover", "summary": "Summary", "allocation": "Allocation", "holdings": "Holdings",
    "returns": "Returns", "views": "Views and notes", "actions": "Action plan",
    "plan_actual": "Plan against actual", "data_requests": "Information needed",
    "memo": "Outside CREST advice", "disclaimer": "Disclaimer",
}  # fmt: skip
WIDEST = 60


def _put(ws: Worksheet, row: int, col: int, value: Value, kind: Kind = "text") -> Any:
    cell: Any = ws.cell(row=row, column=col)
    if value is None or value == "":
        cell.value = None
    elif isinstance(value, Decimal):
        cell.value = value
        cell.number_format = FORMATS[kind] if kind != "text" else "General"
        cell.alignment = RIGHT
    elif isinstance(value, date):
        cell.value = value
        cell.number_format = FORMATS["date"]
        cell.alignment = Alignment(vertical="top", horizontal="left")
    else:
        cell.value = shown(value, kind) if isinstance(value, Foreign) else _clean(value)
        cell.data_type = "s"  # never a formula, whatever the text starts with
        cell.alignment = RIGHT if isinstance(value, Foreign) else WRAP
    return cell


def _clean(text: str) -> str:
    """At most what a cell can hold."""
    return clean(text)[:32000]


def _table(ws: Worksheet, row: int, table: Table) -> int:
    if table.title:
        _put(ws, row, 1, table.title).font = HEADING
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=False)
        row += 1
    if table.note:
        _put(ws, row, 1, table.note).font = MUTED
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=False)
        row += 1
    if not table.rows:
        return row + 1
    for col, column in enumerate(table.columns, 1):
        cell = _put(ws, row, col, column.title)
        cell.font, cell.fill, cell.border = BOLD, SHADE, BELOW
        if column.kind in ("money", "percent", "quantity"):
            cell.alignment = RIGHT
    row += 1
    for values in table.rows:
        for col, (value, column) in enumerate(zip(values, table.columns, strict=True), 1):
            _put(ws, row, col, value, column.kind).border = BELOW
        row += 1
    if table.total is not None:
        for col, (value, column) in enumerate(zip(table.total, table.columns, strict=True), 1):
            cell = _put(ws, row, col, value, column.kind)
            cell.font, cell.border = BOLD, ABOVE
        row += 1
    return row + 1


def _widths(ws: Worksheet, section: Section) -> None:
    widths: dict[int, int] = {}
    for block in section.blocks:
        if not isinstance(block, Table):
            continue
        for col, column in enumerate(block.columns, 1):
            texts = [column.title, *(shown(r[col - 1], column.kind) for r in block.rows)]
            if block.total is not None:
                texts.append(shown(block.total[col - 1], column.kind))
            # Two more digits than shown on paper: the sheet has paise.
            longest = max(len(t) for t in texts) + (5 if column.kind == "money" else 2)
            widths[col] = min(max(widths.get(col, 10), longest), WIDEST)
    for col, width in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = width
    if not widths:
        ws.column_dimensions["A"].width = 100


def _sheet(ws: Worksheet, report: Report, section: Section) -> None:
    ws.sheet_view.showGridLines = False
    _put(ws, 1, 1, section.title if section.key != "cover" else "Portfolio report").font = TITLE
    ws["A1"].alignment = Alignment(wrap_text=False)
    row = 2
    if report.is_draft:
        _put(ws, row, 1, DRAFT_NOTE).font = ALERT
        ws.cell(row=row, column=1).alignment = Alignment(wrap_text=False)
        row += 1
    _put(ws, row, 1, report.footer).font = MUTED
    ws.cell(row=row, column=1).alignment = Alignment(wrap_text=False)
    row += 2
    if section.key == "cover":
        for label, value in (
            ("Client", report.client_name),
            ("Client ID", report.client_code),
            ("As of", day(report.as_of)),
        ):
            _put(ws, row, 1, label).font = BOLD
            _put(ws, row, 2, value)
            row += 1
        ws.column_dimensions["A"].width, ws.column_dimensions["B"].width = 14, WIDEST
    for block in section.blocks:
        if isinstance(block, Paragraph):
            _put(ws, row, 1, block.text)
            row += 2
        elif isinstance(block, Figures):
            for figure in block.items:
                _put(ws, row, 1, figure.label).font = BOLD
                _put(ws, row, 2, figure.value, figure.kind)
                row += 1
            row += 1
        else:
            row = _table(ws, row, block)
    if section.key != "cover":
        _widths(ws, section)
        for block in section.blocks:
            if isinstance(block, Paragraph) and any(isinstance(b, Table) for b in section.blocks):
                # A sentence over a table runs across the columns instead of wrapping in one.
                for cell in ws["A"]:
                    if cell.value == _clean(block.text):
                        cell.alignment = Alignment(wrap_text=False)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    draft = f"{DRAFT_NOTE} \u00b7 " if report.is_draft else ""
    # "&" starts a code in a page footer, and Excel allows 255 characters.
    footer: Any = ws.oddFooter
    footer.left.text = clean(f"{draft}{report.footer}").replace("&", "&&")[:200]
    footer.right.text = "Page &P of &N"
    ws.protection.sheet = True
    ws.protection.formatColumns = False  # a reader may still widen a column


def render_xlsx(report: Report) -> bytes:
    wb = Workbook()
    wb.remove(wb.worksheets[0])
    for section in report.sections:
        _sheet(wb.create_sheet(SHEET_NAMES[section.key]), report, section)
    props = wb.properties
    props.creator = props.lastModifiedBy = AUTHOR
    props.title = clean(report.title)
    wb.security = WorkbookProtection(lockStructure=True)
    out = BytesIO()
    wb.save(out)
    return with_app_properties(out.getvalue())
