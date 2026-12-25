"""The Excel files of the reconciliation (PLAN.md §26.6): the empty sheet for the expected
figures, reading it back, and the report with every difference."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.worksheet.worksheet import Worksheet

from app.reconcile.compare import (
    MEASURES,
    NO_SLEEVE,
    OPEN,
    Actual,
    Amount,
    Expected,
    Outcome,
    Sheet,
    Status,
    key_of,
)
from app.reconcile.sources import ReconcileError
from app.reports.content import AUTHOR, clean
from app.reports.xlsx import FORMATS
from app.template.normalise import CellError, clean_text, excel_error, parse_number, parse_yes_no
from app.template.reader import Issue
from app.template.writer import with_app_properties

AMOUNTS = ("Invested (₹)", "Current Value (₹)", "P&L (₹)")
ONLY = "Advised holdings only (Y/N)"
HEADERS: dict[str, tuple[str, ...]] = {
    "Accounts": ("Account Code", "Advised account (Y/N)", *AMOUNTS, ONLY),
    "Sleeves": ("Sleeve", *AMOUNTS, ONLY),
    "Totals": ("Total", *AMOUNTS),
    "Holdings": ("Account Code", "Holding (name or ISIN)", *AMOUNTS),
}
ADVISED, MEMO = "Advised total", "Memo total"
HELP = (
    "Copy the figures from the Dashboard of the old workbook. Do not copy them from IntelBook: "
    "the comparison would prove nothing.",
    "Amounts are in rupees, not in lakh or crore. A loss is a negative number.",
    "Write n/a where the old workbook has no such figure. An empty cell counts as not filled in "
    "and the reconciliation does not pass. The current value of each account and sleeve, and "
    "the three figures of the advised total, are always needed.",
    f"'{ONLY}': Y when the figure in the old workbook leaves out the non-advised holdings. "
    "Empty means N: all holdings are counted.",
    "Totals: 'Advised total' leaves out the memo accounts and the non-advised holdings; "
    "'Memo total' is everything that was left out.",
    "Holdings is optional. When you list an account there, list all of its holdings; each one "
    "is compared within one rupee. Totals are compared within 0.1%.",
)
MEASURE_NAMES = {"invested": "Invested", "value": "Current value", "pnl": "P&L"}
BOLD = Font(name="Calibri", bold=True, color="0B1B3A")
SHADE = PatternFill("solid", fgColor="F3F5F8")
ALERT = PatternFill("solid", fgColor="FDE8E8")


def _put(ws: Worksheet, row: int, col: int, value: Any) -> Any:
    cell: Any = ws.cell(row=row, column=col)
    if isinstance(value, Decimal):
        cell.value, cell.number_format = value, FORMATS["money"]
    elif value is not None and value != "":
        cell.value = clean(str(value))[:32000]
        cell.data_type = "s"  # never a formula, whatever the text starts with
    return cell


def _table(ws: Worksheet, headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> None:
    for col, header in enumerate(headers, 1):
        cell = _put(ws, 1, col, header)
        cell.font, cell.fill = BOLD, SHADE
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[cell.column_letter].width = 34 if col <= 2 else 20
    for row, values in enumerate(rows, 2):
        for col, value in enumerate(values, 1):
            _put(ws, row, col, value)
    ws.freeze_panes = "A2"


def _save(wb: Workbook, title: str) -> bytes:
    wb.properties.creator = wb.properties.lastModifiedBy = AUTHOR
    wb.properties.title = title
    out = BytesIO()
    wb.save(out)
    return with_app_properties(out.getvalue())


# --- the expected figures --------------------------------------------------------------------


def expected_sheet(actual: Actual) -> bytes:
    """The accounts and sleeves are listed; no figure and no advised flag is filled in, so that
    nothing of IntelBook is compared with itself."""
    wb = Workbook()
    wb.remove(wb.worksheets[0])
    guide = wb.create_sheet("How to fill in")
    guide.column_dimensions["A"].width = 110
    for row, line in enumerate(HELP, 1):
        _put(guide, row, 1, line).alignment = Alignment(wrap_text=True, vertical="top")
    named = {key_of(a.sleeve or NO_SLEEVE): a.sleeve or NO_SLEEVE for a in actual.accounts}
    sleeves = sorted(named.values(), key=str.casefold)  # as they are compared: capitals aside
    rows: dict[str, list[tuple[str, ...]]] = {
        "Accounts": [(a.code,) for a in actual.accounts],
        "Sleeves": [(s,) for s in sleeves],
        "Totals": [(ADVISED,), (MEMO,)],
        "Holdings": [],
    }
    for name, headers in HEADERS.items():
        ws = wb.create_sheet(name)
        _table(ws, headers, rows[name])
        yes_no = DataValidation(type="list", formula1='"Y,N"', allow_blank=True)
        for col, header in enumerate(headers, 1):
            letter = ws.cell(row=1, column=col).column_letter
            if header.endswith("(Y/N)"):
                yes_no.add(f"{letter}2:{letter}500")
            elif header in AMOUNTS:
                for row in range(2, 502):
                    ws.cell(row=row, column=col).number_format = FORMATS["money"]
        if yes_no.sqref:
            ws.add_data_validation(yes_no)
    return _save(wb, "Expected figures")


def _amount(value: Any, place: str) -> Amount:
    if (clean_text(value) or "").casefold() in ("n/a", "na"):
        return Amount(skipped=True)
    if excel_error(value) is not None:
        raise ReconcileError(f"{place}: the cell holds an Excel error.")
    try:
        return Amount(parse_number(value))
    except CellError:
        raise ReconcileError(f"{place}: this is not a number.") from None


def _flag(value: Any, place: str) -> bool | None:
    try:
        return parse_yes_no(value)
    except CellError:
        raise ReconcileError(f"{place}: write Y or N.") from None


def _merged(rows: list[Expected]) -> list[Expected]:
    """A holding written on several rows (a fund in two folios) is one holding."""
    out: dict[tuple[str, str], Expected] = {}
    for row in rows:
        key = ((row.account or "").strip().upper(), key_of(row.key))
        first = out.get(key)
        if first is None:
            out[key] = row
            continue
        figures = {}
        for m in MEASURES:
            a, b = first.figures[m], row.figures[m]
            if a.number is not None and b.number is not None:
                figures[m] = Amount(a.number + b.number)
            else:
                figures[m] = Amount(skipped=a.skipped and b.skipped)
        out[key] = Expected(first.key, figures, account=first.account)
    return list(out.values())


def _unsaved(values: Any, typed: Any, columns: int) -> set[int]:
    """The rows with a formula that gives nothing: Excel never worked it out, or it is empty
    text. Both read as an empty cell."""
    typed.reset_dimensions()
    pairs = zip(
        values.iter_rows(max_col=columns, values_only=True),
        typed.iter_rows(max_col=columns, values_only=True),
        strict=False,
    )
    return {
        number
        for number, (saved, written) in enumerate(pairs, 1)
        if any(v is None and w is not None for v, w in zip(saved, written, strict=False))
    }


def read_expected(data: bytes) -> Sheet:
    """Problems are named by sheet and row only, never by what the cell holds."""
    try:
        wb = load_workbook(BytesIO(data), read_only=True, data_only=True)
        typed = load_workbook(BytesIO(data), read_only=True)  # with the formulas themselves
    except Exception:
        raise ReconcileError("The sheet with the expected figures is not an .xlsx file.") from None
    found: dict[str, list[Expected]] = {}
    try:
        for name, headers in HEADERS.items():
            found[name] = []
            if name not in wb.sheetnames:
                raise ReconcileError(f"The sheet '{name}' is missing.")
            ws = wb[name]
            ws.reset_dimensions()
            rows = ws.iter_rows(max_col=len(headers), values_only=True)
            first = [clean_text(v) for v in next(rows, ())]
            if first != list(headers):
                raise ReconcileError(f"{name}: the column titles were changed.")
            seen: set[str] = set()
            unsaved = _unsaved(ws, typed[name], len(headers))
            for number, values in enumerate(rows, 2):
                if number in unsaved:
                    raise ReconcileError(
                        f"{name} row {number}: a formula here gives no value. Type the "
                        "figure, or clear the cell."
                    )
                cells = dict(zip(headers, (*values, *[None] * len(headers)), strict=False))
                if all(clean_text(v) is None for v in cells.values()):
                    continue
                found[name].append(_row(name, number, cells, seen))
    finally:
        wb.close()
        typed.close()
    totals = {key_of(e.key): e for e in found["Totals"]}
    unknown = set(totals) - {key_of(ADVISED), key_of(MEMO)}
    if unknown:
        raise ReconcileError(f"Totals: only '{ADVISED}' and '{MEMO}' are compared.")
    return Sheet(
        accounts=found["Accounts"],
        sleeves=found["Sleeves"],
        advised=totals.get(key_of(ADVISED)),
        memo=totals.get(key_of(MEMO)),
        holdings=_merged(found["Holdings"]),
    )


def _row(name: str, number: int, cells: dict[str, Any], seen: set[str]) -> Expected:
    place = f"{name} row {number}"
    account = None
    if name == "Holdings":
        account = clean_text(cells["Account Code"])
        key = clean_text(cells["Holding (name or ISIN)"])
        if account is None or key is None:
            raise ReconcileError(f"{place}: the account code and the holding are both needed.")
    else:
        key = clean_text(cells[HEADERS[name][0]])
        if key is None:
            raise ReconcileError(f"{place}: the first column is empty.")
        same = key.upper() if name == "Accounts" else key_of(key)
        if same in seen:
            raise ReconcileError(f"{place}: this one is listed twice.")
        seen.add(same)
    figures = {
        m: _amount(cells[h], f"{place}, {h}") for m, h in zip(MEASURES, AMOUNTS, strict=True)
    }
    return Expected(
        key=key,
        figures=figures,
        advised_only=_flag(cells.get(ONLY), f"{place}, {ONLY}") or False,
        is_advised=_flag(cells.get("Advised account (Y/N)"), f"{place}, Advised account"),
        account=account,
    )


# --- the report ------------------------------------------------------------------------------


def report(outcome: Outcome, issues: Sequence[Issue], accounts: Actual, checked_on: date) -> bytes:
    """Everything, with the client's figures: for the person who ran it, not for sending on."""
    wb = Workbook()
    wb.remove(wb.worksheets[0])
    summary = wb.create_sheet("Result")
    passed = outcome.passed and not issues
    _table(
        summary,
        ("Reconciliation", "PASSED" if passed else "NOT PASSED"),
        [
            ("Checked on", checked_on.strftime("%d-%b-%Y")),
            ("Errors in the template", str(len(issues))),
            *(
                (f"{group}: {status.value}", str(n))
                for group, counts in outcome.counts().items()
                for status, n in counts.items()
            ),
        ],
    )
    ws = wb.create_sheet("Comparison")
    _table(
        ws,
        ("Part", "Item", "Figure", "Result", "Expected", "IntelBook", "Difference", "Remark"),
        (
            (
                c.group, c.item, MEASURE_NAMES.get(c.measure, c.measure.capitalize()),
                c.status.value, c.expected, c.actual, c.difference, c.remark,
            )
            for c in outcome.checks
        ),
    )  # fmt: skip
    for row, check in enumerate(outcome.checks, 2):
        if check.status in OPEN:
            ws.cell(row=row, column=4).fill = ALERT
        elif check.status is Status.NOTED:
            ws.cell(row=row, column=4).font = BOLD
    ws.auto_filter.ref = f"A1:H{len(outcome.checks) + 1}"
    dates = wb.create_sheet("Dates")
    _table(
        dates,
        ("Account Code", "Holdings as of"),
        (
            (a.code, a.as_of.strftime("%d-%b-%Y") if a.as_of else "No holdings")
            for a in accounts.accounts
        ),
    )
    if issues:
        _table(
            wb.create_sheet("Template errors"),
            ("Code", "Sheet", "Row", "Message"),
            ((i.code, i.sheet, str(i.row or ""), i.message) for i in issues),
        )
    return _save(wb, "Reconciliation")
