"""Reads an uploaded IntelBook workbook (PLAN.md §10.2 steps 4 and 7, §11.1, §11.2).

The same spec that drives the writer drives this reader. The file is opened read-only with
`data_only=True`, so only values Excel stored are read and no formula is ever evaluated. The
reader finds problems and keeps going: it returns every issue it found with the rows it could
read. Business rules (codes that exist, duplicates, tie-outs) are not here; they need the
database and come with the change-set builder.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from decimal import Decimal
from io import BytesIO
from typing import Any, Literal

from openpyxl import DEFUSEDXML, load_workbook
from openpyxl.utils import get_column_letter

from app.template.normalise import (
    CellError,
    clean_text,
    excel_error,
    parse_date,
    parse_number,
    parse_yes_no,
)
from app.template.spec import Column, LoadedSpec, Sheet, TemplateSpecError

Level = Literal["error", "warning", "decision", "info"]
SpecLoader = Callable[[str], LoadedSpec]
MAX_LISTED = 8
MAX_SHOWN = 60  # characters of a cell's own text in a message


def shown(text: object) -> str:
    value = str(text)
    return value if len(value) <= MAX_SHOWN else value[:MAX_SHOWN] + "…"


@dataclass(frozen=True)
class Issue:
    code: str
    level: Level
    message: str
    sheet: str | None = None
    row: int | None = None
    column: str | None = None  # the header, as in the file


@dataclass
class Row:
    number: int  # the row in the sheet
    values: dict[str, Any]  # column key -> normalised value (None when blank)


@dataclass
class ReadResult:
    meta: dict[str, str] = field(default_factory=dict)
    spec: LoadedSpec | None = None
    sheets: dict[str, list[Row]] = field(default_factory=dict)
    issues: list[Issue] = field(default_factory=list)
    row_count: int = 0
    failed_cells: set[tuple[str, int, str]] = field(default_factory=set)

    @property
    def structure_ok(self) -> bool:
        """True when the file can be read as the template (no E-1xx)."""
        return self.structure_issue is None

    @property
    def structure_issue(self) -> Issue | None:
        """The first reason the file cannot be read as the template."""
        return next((i for i in self.issues if i.code.startswith("E-1")), None)

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.level == "error"]


def _key(text: Any) -> str:
    return (clean_text(text) or "").casefold()


def _list_text(items: list[str]) -> str:
    shown = ", ".join(items[:MAX_LISTED])
    return shown + (f" and {len(items) - MAX_LISTED} more" if len(items) > MAX_LISTED else "")


# openpyxl refuses XML entities (a small file that unpacks without end, or that names a file on
# the server) only when defusedxml is installed; without it uploads must not be read at all.
if not DEFUSEDXML:
    raise RuntimeError("defusedxml is not installed: uploads cannot be read safely")


def read_workbook(data: bytes, load_spec: SpecLoader) -> ReadResult:
    result = ReadResult()
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
    except Exception:
        result.issues.append(
            Issue(
                "E-001",
                "error",
                "Only .xlsx files made from the IntelBook template can be uploaded.",
            )
        )
        return result
    try:
        _read(wb, load_spec, result)
    finally:
        wb.close()
    return result


def _meta(wb: Any, result: ReadResult) -> None:
    if "_meta" not in wb.sheetnames:
        return
    for row in wb["_meta"].iter_rows(min_row=2, max_col=2, values_only=True):
        key, value = clean_text(row[0]), clean_text(row[1]) if len(row) > 1 else None
        if key:
            result.meta[key] = value or ""


def _read(wb: Any, load_spec: SpecLoader, result: ReadResult) -> None:
    _meta(wb, result)
    version = result.meta.get("template_version", "")
    unsupported = Issue(
        "E-101",
        "error",
        f"Template version {version or 'unknown'} is not supported. "
        "Please download a new template.",
    )
    if not version:
        result.issues.append(unsupported)
        return
    try:
        result.spec = load_spec(version)
    except TemplateSpecError:
        result.issues.append(unsupported)
        return
    spec = result.spec.spec
    names = {_key(n): n for n in wb.sheetnames}
    for sheet in spec.sheets:
        if not sheet.has_columns:
            continue
        actual = names.get(_key(sheet.name))
        if actual is None:
            result.issues.append(
                Issue("E-102", "error", f"Sheet '{sheet.name}' is missing.", sheet=sheet.name)
            )
            continue
        ws = wb[actual]
        ws.reset_dimensions()
        if sheet.role == "key_value":
            _read_key_value(ws, sheet, result)
        else:
            _read_table(ws, sheet, result, spec.max_data_rows)
    if not result.structure_ok:
        return
    for sheet_name, keys in result.spec.unsaved.items():
        _drop_unsaved(spec.sheet(sheet_name), keys, result)


# --- structure -------------------------------------------------------------------------------


def _drop_unsaved(sheet: Sheet, keys: list[str], result: ReadResult) -> None:
    """Blank the columns this release cannot save, so no change is shown that would be lost."""
    used: list[str] = []
    for key in keys:
        filled = [r for r in result.sheets.get(sheet.name, []) if r.values.get(key) is not None]
        for row in filled:
            row.values[key] = None
        if filled:
            used.append(sheet.column(key).header)
    if used:
        result.issues.append(
            Issue(
                "W-110",
                "warning",
                f"{sheet.name}: IntelBook does not save these columns yet: {_list_text(used)}.",
                sheet=sheet.name,
            )
        )


def _header_issues(sheet: Sheet, found: list[str], result: ReadResult, *, start: int = 1) -> bool:
    """Compare the headers in file order with the spec. Returns True when they agree."""
    expected = [c.header for c in sheet.columns]
    ok = True
    for index, header in enumerate(expected):
        if index >= len(found) or _key(found[index]) != _key(header):
            ok = False
            result.issues.append(
                Issue(
                    "E-103",
                    "error",
                    f"{sheet.name}: column '{header}' is missing or out of order.",
                    sheet=sheet.name,
                    column=header,
                )
            )
    extra = [h for h in found[len(expected) :] if h]
    if ok and extra:
        result.issues.append(
            Issue(
                "W-110",
                "warning",
                f"{sheet.name}: extra columns will be ignored: {_list_text(extra)}.",
                sheet=sheet.name,
            )
        )
    return ok


def _read_table(ws: Any, sheet: Sheet, result: ReadResult, max_rows: int) -> None:
    rows = ws.iter_rows(min_row=1)
    header_cells = next(rows, ())
    width = len(sheet.columns)
    found = [clean_text(c.value) or "" for c in header_cells]
    if not _header_issues(sheet, found, result):
        return
    parsed: list[Row] = []
    for number, cells in enumerate(rows, start=2):
        used = cells[:width]
        if all(clean_text(c.value) is None and excel_error(c.value) is None for c in used):
            continue
        parsed.append(_read_row(sheet, number, used, result))
        if len(parsed) > max_rows:
            result.issues.append(
                Issue(
                    "E-002",
                    "error",
                    f"{sheet.name}: file is too large (max {max_rows:,} rows per sheet).",
                    sheet=sheet.name,
                )
            )
            return
    result.sheets[sheet.name] = parsed
    result.row_count += len(parsed)


def _read_key_value(ws: Any, sheet: Sheet, result: ReadResult) -> None:
    all_rows = list(ws.iter_rows(min_row=1, max_col=2))
    found = [clean_text(r[0].value) or "" if r else "" for r in all_rows]
    bad = False
    for index, column in enumerate(sheet.columns, start=1):
        if index >= len(found) or _key(found[index]) != _key(column.header):
            bad = True
            result.issues.append(
                Issue(
                    "E-103",
                    "error",
                    f"{sheet.name}: column '{column.header}' is missing or out of order.",
                    sheet=sheet.name,
                    column=column.header,
                )
            )
    if bad:
        return
    values: dict[str, Any] = {}
    for index, column in enumerate(sheet.columns, start=1):
        cell = all_rows[index][1] if len(all_rows[index]) > 1 else None
        values[column.key] = _cell(sheet, column, index + 1, cell, result, col_letter="B")
    _check_required_and_ranges(sheet, 2, values, result, key_value=True)
    result.sheets[sheet.name] = [Row(2, values)]


# --- cells -----------------------------------------------------------------------------------


def _read_row(sheet: Sheet, number: int, cells: Any, result: ReadResult) -> Row:
    values: dict[str, Any] = {}
    for index, column in enumerate(sheet.columns):
        cell = cells[index] if index < len(cells) else None
        values[column.key] = _cell(
            sheet, column, number, cell, result, col_letter=get_column_letter(index + 1)
        )
    _check_required_and_ranges(sheet, number, values, result)
    return Row(number, values)


def _cell(
    sheet: Sheet, column: Column, row: int, cell: Any, result: ReadResult, *, col_letter: str
) -> Any:
    raw = None if cell is None else cell.value

    place = f"{sheet.name} row {row} col {col_letter}"

    def issue(code: str, text: str) -> None:
        result.failed_cells.add((sheet.name, row, column.header))
        result.issues.append(
            Issue(
                code, "error", f"{place}: {text}", sheet=sheet.name, row=row, column=column.header
            )
        )

    err = excel_error(raw)
    if err is not None:
        issue("E-205", f"cell contains {err}.")
        return None
    try:
        match column.type:
            case "num" | "int" | "pct":
                fmt = getattr(cell, "number_format", "") or ""
                number = parse_number(raw, percent=column.type == "pct", percent_format="%" in fmt)
                if (
                    number is not None
                    and column.type == "int"
                    and number != number.to_integral_value()
                ):
                    raise CellError("number", str(number))
                return number
            case "date":
                return parse_date(raw)
            case "yn":
                return parse_yes_no(raw)
            case "code":
                return _code(sheet, column, raw, result, row, issue)
            case _:
                return clean_text(raw)
    except CellError as exc:
        if exc.kind == "date":
            issue("E-203", f"invalid date '{shown(exc.shown)}'. Use DD-MMM-YYYY.")
        elif exc.kind == "yn":
            issue("E-204", f"'{shown(exc.shown)}' is not a valid option. Allowed: Y, N.")
        else:
            issue("E-202", f"expected a number, got '{shown(exc.shown)}'.")
        return None


def _code(
    sheet: Sheet,
    column: Column,
    raw: Any,
    result: ReadResult,
    row: int,
    issue: Callable[[str, str], None],
) -> str | None:
    text = clean_text(raw)
    if text is None:
        return None
    spec = result.spec.spec if result.spec else None
    value_list = spec.lists.get(column.list) if spec and column.list else None
    if value_list is not None and value_list.source == "enum":
        by_text = {_key(v.label): v.value for v in value_list.values}
        by_text.update({_key(v.value): v.value for v in value_list.values})
        found = by_text.get(_key(text))
        if found is None:
            allowed = _list_text([v.label for v in value_list.values])
            issue("E-204", f"'{shown(text)}' is not a valid option. Allowed: {allowed}.")
            return None
        return found
    if column.pattern is not None:
        text = text.upper()
        if not re.fullmatch(column.pattern, text):
            issue("E-213", f"'{shown(text)}' is not a valid {column.header}.")
            return None
    return text


def _check_required_and_ranges(
    sheet: Sheet, row: int, values: dict[str, Any], result: ReadResult, *, key_value: bool = False
) -> None:
    for index, column in enumerate(sheet.columns):
        value = values.get(column.key)
        letter = "B" if key_value else get_column_letter(index + 1)
        place = row if not key_value else index + 2
        if value is None:
            if column.required and not _already_reported(result, sheet.name, place, column.header):
                result.issues.append(
                    Issue(
                        "E-201",
                        "error",
                        f"{sheet.name} row {place} col {letter}: {column.header} is required.",
                        sheet=sheet.name,
                        row=place,
                        column=column.header,
                    )
                )
            continue
        if isinstance(value, Decimal):
            low = column.min
            if (low is not None and value < Decimal(str(low))) or (
                column.min_exclusive is not None and value <= Decimal(str(column.min_exclusive))
            ):
                result.issues.append(
                    Issue(
                        "E-209",
                        "error",
                        f"{sheet.name} row {place} col {letter}: {column.header} is below "
                        "the allowed minimum.",
                        sheet=sheet.name,
                        row=place,
                        column=column.header,
                    )
                )
        if isinstance(value, str) and column.max_length and len(value) > column.max_length:
            result.issues.append(
                Issue(
                    "E-213",
                    "error",
                    f"{sheet.name} row {place} col {letter}: {column.header} is too long "
                    f"(max {column.max_length}).",
                    sheet=sheet.name,
                    row=place,
                    column=column.header,
                )
            )


def _already_reported(result: ReadResult, sheet: str, row: int, header: str) -> bool:
    """A cell that failed to parse has been reported already; it is not also 'required'."""
    return (sheet, row, header) in result.failed_cells
