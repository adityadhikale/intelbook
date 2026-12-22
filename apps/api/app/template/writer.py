"""Writes the IntelBook Excel template from the spec (PLAN.md M3, §9).

Phase 0 writes the blank template. Pre-filled downloads (current data, next update) and the
Summary totals come with the reader in Phase 1; they use the same layout code.

Rules from the plan that this module keeps:
- No macros, and no cell formulas outside the view-only Summary sheet. Every text value is
  written as text, never as a formula, even if it starts with "=".
- Header row 1, frozen; data from row 2. Blue header = required, white = optional, grey =
  system (locked). Headers and system sheets are protected without a password.
- Dropdowns for coded fields; fixed lists live in the hidden `_lists` sheet.
- Workbook author and last-modified-by are "CREST".
"""

from __future__ import annotations

import re
import secrets
import zipfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.cell.cell import Cell, MergedCell
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Protection, Side
from openpyxl.utils import get_column_letter
from openpyxl.workbook.protection import WorkbookProtection
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from app.template.spec import Column, LoadedSpec, Sheet, TemplateSpec, ValueList

Mode = Literal["blank", "current", "next"]
AUTHOR = "CREST"
# Excel limits a validation message title to 32 characters and its text to 255.
ERROR_TITLE_MAX = 32
ERROR_TEXT_MAX = 255
LAST_COLUMN = 16384  # XFD
FORMULA_START = ("=", "+", "-", "@")
IST = timezone(timedelta(hours=5, minutes=30), "IST")

# Colours (PLAN.md §9.3 / M3).
REQUIRED_FILL = PatternFill("solid", fgColor="1F4E79")  # blue
OPTIONAL_FILL = PatternFill("solid", fgColor="FFFFFF")  # white
SYSTEM_FILL = PatternFill("solid", fgColor="D9D9D9")  # grey
REQUIRED_FONT = Font(bold=True, color="FFFFFF")
HEADER_FONT = Font(bold=True, color="1F1F1F")
TITLE_FONT = Font(bold=True, size=14)
SECTION_FONT = Font(bold=True, size=12)
THIN = Side(style="thin", color="A6A6A6")
HEADER_BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
WRAP = Alignment(wrap_text=True, vertical="top")
UNLOCKED = Protection(locked=False)
LOCKED = Protection(locked=True)

NUMBER_FORMATS = {
    "date": "dd-mmm-yyyy",
    "text": "@",
    "code": "@",
    "id": "@",
    "yn": "@",
    "int": "0",
    "num": "General",
    # Not a percent format: Excel would turn a typed 0.5 into 50%. A plain number is
    # percentage points (0.5 = 0.5%); a value typed with % gets a percent format from Excel
    # and holds a fraction. The reader tells them apart by the cell's number format.
    "pct": "General",
}
TYPE_LABELS = {
    "text": "Text",
    "code": "Code (list)",
    "date": "Date",
    "num": "Number",
    "int": "Whole number",
    "pct": "Percent (type 12.5 or 12.5%)",
    "yn": "Y or N",
    "id": "System ID",
}


@dataclass(frozen=True)
class TemplateData:
    """What a pre-filled download holds. `client` is the Client sheet (column key -> value);
    `tables` is the rows of each table sheet by sheet name, each row a column key -> value
    mapping. Coded values are the stored ones (the writer writes the dropdown label)."""

    client: dict[str, Any] = field(default_factory=dict)
    tables: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


@dataclass(frozen=True)
class TemplateRequest:
    """What to write. `lists` fills the `database` dropdown lists (e.g. products, users);
    lists not given use the spec's defaults, or no dropdown when there are none."""

    mode: Mode = "blank"
    client_code: str | None = None
    data_version: int = 0
    exported_by: str = ""
    lists: dict[str, list[str]] = field(default_factory=dict)
    data: TemplateData = field(default_factory=TemplateData)
    now: datetime | None = None


def template_filename(client_code: str | None, mode: Mode, day: date) -> str:
    """IntelBook_<ClientID>_<YYYY-MM-DD>_<mode>.xlsx (PLAN.md M3). Without a client (a blank
    template for a client not yet in IntelBook) the Client ID part is left out."""
    stamp = day.strftime("%Y-%m-%d")
    if client_code:
        return f"IntelBook_{client_code}_{stamp}_{mode}.xlsx"
    return f"IntelBook_{stamp}_{mode}.xlsx"


def write_template(loaded: LoadedSpec, request: TemplateRequest) -> bytes:
    if request.mode != "blank" and not request.client_code:
        raise ValueError("a pre-filled template is made for a client")
    client_pattern = loaded.spec.sheet_by_role("key_value").column("client_code").pattern
    if request.client_code is not None and not re.fullmatch(
        client_pattern or ".+", request.client_code
    ):
        raise ValueError("client_code must look like CCL-000001")
    unknown = set(request.lists) - {
        name for name, vl in loaded.spec.lists.items() if vl.source == "database"
    }
    if unknown:
        raise ValueError(f"not database lists: {sorted(unknown)}")
    return _Writer(loaded, request).build()


def sheet_ref(name: str) -> str:
    """A sheet name as used in a reference, always quoted: 'REITs & InvITs'."""
    return "'" + name.replace("'", "''") + "'"


def set_text(cell: Cell | MergedCell, value: str | None) -> None:
    """Write a value as plain text: never a formula, whatever it starts with. Text that
    starts like a formula also gets the apostrophe prefix (quotePrefix), so editing the cell
    in Excel keeps it text (PLAN.md §22.8)."""
    cell.value = value
    if value is not None:
        cell.data_type = "s"
        if value.startswith(FORMULA_START):
            cell.quotePrefix = True


class _Writer:
    def __init__(self, loaded: LoadedSpec, request: TemplateRequest) -> None:
        self.spec: TemplateSpec = loaded.spec
        self.checksum = loaded.checksum
        self.request = request
        self.now = (request.now or datetime.now(UTC)).astimezone(UTC)
        self.wb = Workbook()
        self.list_ranges: dict[str, str] = {}  # list name -> absolute range in _lists
        self.last_row = self.spec.max_data_rows + 1

    def build(self) -> bytes:
        default = self.wb.active
        if default is not None:
            self.wb.remove(default)
        sheets = {s.name: self.wb.create_sheet(s.name) for s in self.spec.sheets}
        # _lists first, so data sheets can point their dropdowns at it.
        self._write_lists(sheets[self.spec.sheet_by_role("lists").name])
        for sheet in self.spec.sheets:
            ws = sheets[sheet.name]
            match sheet.role:
                case "instructions":
                    self._write_instructions(ws)
                case "key_value":
                    self._write_key_value(ws, sheet)
                case "table":
                    self._write_table(ws, sheet)
                case "summary":
                    self._write_summary(ws)
                case "meta":
                    self._write_meta(ws)
                case "lists":
                    pass
        self.wb.active = 0
        self._set_properties()
        # Sheets cannot be added, removed, renamed, moved or unhidden by accident.
        self.wb.security = WorkbookProtection(lockStructure=True)
        out = BytesIO()
        self.wb.save(out)
        return _with_app_properties(out.getvalue())

    # --- properties -------------------------------------------------------------------

    def _set_properties(self) -> None:
        props = self.wb.properties
        props.creator = AUTHOR
        props.lastModifiedBy = AUTHOR
        props.title = f"{self.spec.title} {self.spec.version}"
        props.subject = None
        props.description = None
        props.keywords = None
        props.created = self.now.replace(tzinfo=None)
        props.modified = self.now.replace(tzinfo=None)

    # --- hidden sheets ------------------------------------------------------------------

    def _list_labels(self, name: str, value_list: ValueList) -> list[str]:
        if value_list.source == "combined":
            labels: list[str] = []
            for part in value_list.parts:
                labels += self._list_labels(part, self.spec.lists[part])
            return list(dict.fromkeys(labels))
        if value_list.source == "database" and name in self.request.lists:
            return list(self.request.lists[name])
        return value_list.labels()

    def _write_lists(self, ws: Worksheet) -> None:
        col = 0
        for name, value_list in self.spec.lists.items():
            if value_list.source == "sheet":
                continue
            col += 1
            letter = get_column_letter(col)
            set_text(ws.cell(row=1, column=col), name)
            ws.cell(row=1, column=col).font = HEADER_FONT
            labels = self._list_labels(name, value_list)
            for row, label in enumerate(labels, start=2):
                set_text(ws.cell(row=row, column=col), label)
            ws.column_dimensions[letter].width = max(14, len(name) + 2)
            if labels:
                ref = f"{sheet_ref(ws.title)}!${letter}$2:${letter}${len(labels) + 1}"
                self.list_ranges[name] = ref
        ws.sheet_state = "hidden"
        self._protect(ws, editable=False)

    def _write_meta(self, ws: Worksheet) -> None:
        values = {
            "template_version": self.spec.version,
            "client_code": self.request.client_code or "",
            "data_version": str(self.request.data_version),
            "mode": self.request.mode,
            "exported_at": self.now.isoformat().replace("+00:00", "Z"),
            "exported_by": self.request.exported_by,
            "spec_checksum": self.checksum,
            "file_nonce": secrets.token_hex(16),
        }
        set_text(ws.cell(row=1, column=1), "key")
        set_text(ws.cell(row=1, column=2), "value")
        for row, meta in enumerate(self.spec.meta_fields, start=2):
            set_text(ws.cell(row=row, column=1), meta.key)
            set_text(ws.cell(row=row, column=2), values.get(meta.key, ""))
        ws.column_dimensions["A"].width = 18
        ws.column_dimensions["B"].width = 70
        ws.sheet_state = "hidden"
        self._protect(ws, editable=False)

    # --- data sheets --------------------------------------------------------------------

    def _style_header(self, cell: Cell | MergedCell, column: Column) -> None:
        if column.system:
            cell.fill, cell.font = SYSTEM_FILL, HEADER_FONT
        elif column.required:
            cell.fill, cell.font = REQUIRED_FILL, REQUIRED_FONT
        else:
            cell.fill, cell.font = OPTIONAL_FILL, HEADER_FONT
        cell.border = HEADER_BORDER
        cell.alignment = Alignment(wrap_text=True, vertical="center")
        cell.protection = LOCKED
        note = self._column_note(column)
        if note:
            comment = Comment(note, AUTHOR)
            comment.width, comment.height = 320, 140
            cell.comment = comment

    def _column_note(self, column: Column) -> str:
        parts = ["Required." if column.required else "Optional."]
        if column.system:
            parts = ["Filled by IntelBook."]
        allowed = self._allowed_text(column)
        if allowed:
            parts.append(allowed)
        if column.rule:
            parts.append(column.rule + ("" if column.rule.endswith(".") else "."))
        return " ".join(parts)

    def _allowed_text(self, column: Column) -> str:
        if column.list is None:
            return ""
        value_list = self.spec.lists[column.list]
        if value_list.source == "enum":
            labels = ", ".join(value_list.labels())
            return f"Choose: {labels}." if value_list.strict else f"For example: {labels}."
        if value_list.source == "sheet":
            return f"Choose a code from the {value_list.sheet} sheet."
        return f"Choose from the list ({value_list.description or column.list})."

    def _validation(self, column: Column) -> DataValidation | None:
        """One validation per column (Excel allows one per cell): a dropdown for listed
        columns, otherwise a type check. Lists from the spec stop wrong entries; lists of
        codes and type checks warn, because the full checks run on upload."""
        if column.system:
            # The cell stays unlocked so its row can be deleted, but nothing can be typed in.
            return DataValidation(
                type="textLength",
                operator="lessThanOrEqual",
                formula1="0",
                allow_blank=True,
                errorStyle="stop",
                showErrorMessage=True,
                error="Filled by IntelBook. Leave this cell as it is.",
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
        if column.list is not None:
            formula = self._list_formula(column.list)
            if formula is None:
                return None
            strict = self.spec.lists[column.list].strict
            dv = DataValidation(
                type="list",
                formula1=formula,
                allow_blank=True,
                errorStyle="stop" if strict else "warning",
                showErrorMessage=True,
                error=_limit(self._allowed_text(column), ERROR_TEXT_MAX),
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
            return dv
        if column.type == "date":
            return DataValidation(
                type="date",
                operator="greaterThanOrEqual",
                formula1="DATE(1900,1,1)",
                allow_blank=True,
                errorStyle="warning",
                showErrorMessage=True,
                error="Enter a date, e.g. 31-Dec-2025.",
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
        if column.type == "pct":
            # Percentage points (or a fraction when typed with %): warn beyond 1000%.
            bottom = -1000.0 if column.min is None else column.min
            return DataValidation(
                type="decimal",
                operator="between",
                formula1=_number(bottom),
                formula2="1000",
                allow_blank=True,
                errorStyle="warning",
                showErrorMessage=True,
                error="Enter a percent: 12.5 or 12.5% both mean 12.5%.",
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
        if column.type in ("num", "int"):
            low = column.min if column.min is not None else column.min_exclusive
            kind: Literal["whole", "decimal"] = "whole" if column.type == "int" else "decimal"
            if low is None:
                return DataValidation(
                    type=kind,
                    operator="between",
                    formula1="-1E+15",
                    formula2="1E+15",
                    allow_blank=True,
                    errorStyle="warning",
                    showErrorMessage=True,
                    error="Enter a number.",
                    errorTitle=_limit(column.header, ERROR_TITLE_MAX),
                )
            exclusive = column.min is None
            return DataValidation(
                type=kind,
                operator="greaterThan" if exclusive else "greaterThanOrEqual",
                formula1=_number(low),
                allow_blank=True,
                errorStyle="warning",
                showErrorMessage=True,
                error=f"Enter a number {'above' if exclusive else 'of at least'} {_number(low)}.",
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
        if column.type == "text" and column.max_length:
            return DataValidation(
                type="textLength",
                operator="lessThanOrEqual",
                formula1=str(column.max_length),
                allow_blank=True,
                errorStyle="warning",
                showErrorMessage=True,
                error=f"Use at most {column.max_length:,} characters.",
                errorTitle=_limit(column.header, ERROR_TITLE_MAX),
            )
        return None

    def _list_formula(self, list_name: str) -> str | None:
        value_list = self.spec.lists[list_name]
        if value_list.source == "sheet":
            sheet = self.spec.sheet(value_list.sheet or "")
            index = [c.key for c in sheet.columns].index(value_list.column or "") + 1
            letter = get_column_letter(index)
            name = sheet_ref(sheet.name)
            # The codes typed so far: the range grows with the rows in use.
            return (
                f"OFFSET({name}!${letter}$2,0,0,"
                f"MAX(1,COUNTA({name}!${letter}$2:${letter}${self.last_row})),1)"
            )
        return self.list_ranges.get(list_name)

    def _put(self, cell: Cell | MergedCell, column: Column, value: Any) -> None:
        """Write one data value the way the reader will read it back."""
        if value is None or isinstance(cell, MergedCell):
            return
        cell.protection = UNLOCKED
        cell.number_format = NUMBER_FORMATS[column.type]
        match column.type:
            case "yn":
                set_text(cell, "Y" if value else "N")
            case "date":
                cell.value = value
            case "num" | "int" | "pct":
                cell.value = _numeric(column, value)
            case "code":
                set_text(cell, self._label(column, str(value)))
            case _:
                set_text(cell, str(value))

    def _label(self, column: Column, value: str) -> str:
        value_list = self.spec.lists.get(column.list or "")
        if value_list is not None and value_list.source == "enum":
            return next((v.label for v in value_list.values if v.value == value), value)
        return value

    def _write_table(self, ws: Worksheet, sheet: Sheet) -> None:
        for index, column in enumerate(sheet.columns, start=1):
            letter = get_column_letter(index)
            cell = ws.cell(row=1, column=index)
            set_text(cell, column.header)
            self._style_header(cell, column)
            dim = ws.column_dimensions[letter]
            dim.width = _width(column)
            dim.number_format = NUMBER_FORMATS[column.type]
            # Data cells stay unlocked, system ones too: protected Excel refuses to delete a
            # row that holds a locked cell. System cells refuse typing by validation instead.
            dim.protection = UNLOCKED
            if column.system:
                dim.fill = SYSTEM_FILL  # grey: filled by IntelBook, read-only
            dv = self._validation(column)
            if dv is not None:
                dv.add(f"{letter}2:{letter}{self.last_row}")
                ws.add_data_validation(dv)
        # Columns right of the spec stay unlocked: protected Excel refuses to delete a row
        # that holds a locked cell. Extra columns are ignored on upload.
        for offset, row in enumerate(self.request.data.tables.get(sheet.name, [])):
            if offset + 2 > self.last_row:
                raise ValueError(f"{sheet.name}: more rows than the template holds")
            notes = row.get("_reference")
            for index, column in enumerate(sheet.columns, start=1):
                cell = ws.cell(row=offset + 2, column=index)
                self._put(cell, column, row.get(column.key))
                if isinstance(notes, dict) and column.key in notes:
                    # "Next update": the old value as a note on the empty cell, which stays
                    # open for typing (a cell without a style would be locked).
                    cell.protection = UNLOCKED
                    cell.number_format = NUMBER_FORMATS[column.type]
                    cell.comment = Comment(f"Last value: {notes[column.key]}", "CREST")
        first_extra = len(sheet.columns) + 1
        extra = ws.column_dimensions[get_column_letter(first_extra)]
        extra.min, extra.max = first_extra, LAST_COLUMN
        extra.protection = UNLOCKED
        ws.row_dimensions[1].height = 32
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = f"A1:{get_column_letter(len(sheet.columns))}1"
        self._protect(ws, editable=True)

    def _write_key_value(self, ws: Worksheet, sheet: Sheet) -> None:
        for col, title in ((1, "Field"), (2, "Value")):
            cell = ws.cell(row=1, column=col)
            set_text(cell, title)
            cell.font, cell.border, cell.protection = HEADER_FONT, HEADER_BORDER, LOCKED
        for row, column in enumerate(sheet.columns, start=2):
            label = ws.cell(row=row, column=1)
            set_text(label, column.header)
            self._style_header(label, column)
            value = ws.cell(row=row, column=2)
            value.number_format = NUMBER_FORMATS[column.type]
            value.protection = UNLOCKED
            value.border = HEADER_BORDER
            if column.key == "client_code" and self.request.client_code:
                set_text(value, self.request.client_code)
            else:
                self._put(value, column, self.request.data.client.get(column.key))
            dv = self._validation(column)
            if dv is not None:
                dv.add(f"B{row}")
                ws.add_data_validation(dv)
        ws.column_dimensions["A"].width = 26
        ws.column_dimensions["B"].width = 48
        ws.freeze_panes = "A2"
        self._protect(ws, editable=True)

    # --- view-only sheets ---------------------------------------------------------------

    def _write_instructions(self, ws: Worksheet) -> None:
        spec = self.spec
        row = 1

        def line(text: str, font: Font | None = None, col: int = 1) -> None:
            nonlocal row
            cell = ws.cell(row=row, column=col)
            set_text(cell, text)
            cell.alignment = WRAP
            if font is not None:
                cell.font = font
            row += 1

        line(f"{spec.title} ({spec.version})", TITLE_FONT)
        line("Prepared by CREST. For internal use; contains client data once filled in.")
        row += 1
        line("How to use this file", SECTION_FONT)
        for text in (
            "1. Fill one sheet per kind of data. The sheet says what the data is; the Account "
            "Code says where it belongs (account, holder, client).",
            "2. Row 1 holds the headers. Enter data from row 2. Do not rename, move or delete "
            "columns or sheets; extra columns on the right are ignored.",
            "3. Amounts are in rupees (not lakh or crore) unless the header says otherwise.",
            "4. Dates as Excel dates, or as text in DD-MMM-YYYY, DD/MM/YYYY or YYYY-MM-DD.",
            "5. Each holdings row carries its own As-of Date. For one account and date, list "
            "the complete position list: positions left out are treated as sold.",
            "6. A Quantity of 0 means the position is closed.",
            "7. Add rows below the last filled row (or type into the next empty row). A row "
            "inserted directly under the headers takes the header's locked format.",
            "8. Percent columns: 12.5 or 12.5% both mean 12.5%, and 0.5 or 0.5% both mean "
            "0.5%. Do not enter fractions such as 0.125 for 12.5%.",
            "9. Upload the file in IntelBook. Nothing is saved until you review and commit.",
        ):
            line(text)
        row += 1
        line("Colour legend", SECTION_FONT)
        for fill, font, text in (
            (REQUIRED_FILL, REQUIRED_FONT, "Required column"),
            (OPTIONAL_FILL, HEADER_FONT, "Optional column"),
            (SYSTEM_FILL, HEADER_FONT, "Filled by IntelBook (do not edit)"),
        ):
            cell = ws.cell(row=row, column=1)
            set_text(cell, text)
            cell.fill, cell.font, cell.border = fill, font, HEADER_BORDER
            row += 1
        row += 1
        line("Sheets", SECTION_FONT)
        for col, title in enumerate(("#", "Sheet", "Purpose"), start=1):
            cell = ws.cell(row=row, column=col)
            set_text(cell, title)
            cell.font, cell.border = HEADER_FONT, HEADER_BORDER
        row += 1
        for sheet in spec.visible_sheets:
            ws.cell(row=row, column=1).value = sheet.index
            set_text(ws.cell(row=row, column=2), sheet.name)
            set_text(ws.cell(row=row, column=3), sheet.purpose)
            ws.cell(row=row, column=3).alignment = WRAP
            row += 1
        for sheet in spec.data_sheets:
            row += 1
            line(f"{sheet.index}. {sheet.name}", SECTION_FONT)
            titles = ("Column", "Required", "Type", "Allowed values and rules", "Unit")
            for col, title in enumerate(titles, start=1):
                cell = ws.cell(row=row, column=col)
                set_text(cell, title)
                cell.font, cell.border = HEADER_FONT, HEADER_BORDER
            row += 1
            for column in sheet.columns:
                rules = " ".join(
                    part for part in (self._allowed_text(column), column.rule or "") if part
                )
                values = (
                    column.header,
                    "Yes" if column.required else ("System" if column.system else ""),
                    TYPE_LABELS[column.type],
                    rules,
                    column.unit or "",
                )
                for col, value in enumerate(values, start=1):
                    cell = ws.cell(row=row, column=col)
                    set_text(cell, value)
                    cell.alignment = WRAP
                row += 1
        for letter, width in (("A", 30), ("B", 22), ("C", 26), ("D", 70), ("E", 12)):
            ws.column_dimensions[letter].width = width
        self._protect(ws, editable=False)

    def _write_summary(self, ws: Worksheet) -> None:
        set_text(ws.cell(row=1, column=1), "Summary (view only)")
        ws.cell(row=1, column=1).font = TITLE_FONT
        set_text(
            ws.cell(row=2, column=1),
            "Totals by account, sleeve and asset class appear here in files downloaded with "
            "client data. This sheet is never read on upload.",
        )
        ws.cell(row=2, column=1).alignment = WRAP
        ws.column_dimensions["A"].width = 100
        self._protect(ws, editable=False)

    # --- protection ---------------------------------------------------------------------

    @staticmethod
    def _protect(ws: Worksheet, *, editable: bool) -> None:
        """Protect without a password (against accidents, not people). On data sheets the
        unlocked input columns stay editable and rows can be added, deleted, sorted and
        filtered; on view-only sheets nothing can be changed."""
        protection = ws.protection
        protection.sheet = True
        protection.selectLockedCells = False
        protection.selectUnlockedCells = False
        protection.formatColumns = not editable
        protection.formatRows = not editable
        protection.insertRows = not editable
        protection.deleteRows = not editable
        protection.sort = not editable
        protection.autoFilter = not editable


APP_PROPERTIES = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
    "<Application>IntelBook</Application><Company>CREST</Company></Properties>"
)


def _with_app_properties(data: bytes) -> bytes:
    """Replace the library's application stamp in docProps/app.xml: the file's properties
    name only CREST and IntelBook (PLAN.md §22.9)."""
    out = BytesIO()
    with (
        zipfile.ZipFile(BytesIO(data)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as target,
    ):
        for item in source.infolist():
            content = source.read(item.filename)
            if item.filename == "docProps/app.xml":
                content = APP_PROPERTIES.encode()
            target.writestr(item, content, compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


def _numeric(column: Column, value: Any) -> Any:
    """A whole number for an int column; text that is not a number (a code kept as text) is
    written as it is rather than failing the download."""
    try:
        return int(value) if column.type == "int" else float(value)
    except (TypeError, ValueError):
        return str(value)


def _width(column: Column) -> float:
    if column.type == "date":
        return 14
    if column.key in ("notes", "note", "resolution", "rule", "detail"):
        return 40
    return min(max(len(column.header) + 4, 12), 32)


def _limit(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _number(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else repr(value)
