"""Business rules that need only the file and the codes already in the database
(PLAN.md §10.2 steps 8 and 11, §11.2).

Pure: nothing here touches the database. The caller says which codes exist for this client and
which exist for other clients, and gets back issues in the same shape the reader uses. Rules that
need instrument matching (W-3xx, D-3xx) or the previous snapshot (W-303 to W-309) come with the
matcher and the change-set builder.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from openpyxl.utils import get_column_letter

from app.core.security.pan import pan_matches_type
from app.template.holdingline import slot_of
from app.template.normalise import clean_text, name_key
from app.template.reader import Issue, ReadResult, Row, shown
from app.template.spec import Sheet

ISIN_SHAPE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
PLAN_TOTAL_TOLERANCE = Decimal("0.5")
HUNDRED = Decimal(100)
MANAGER_FEES = ("operation_fee_pct", "management_fee_pct", "performance_fee_pct", "hurdle_pct")
CREST_FEE = "crest_fee_pct"
# How an investment is found: account code, `product_key`, start date.
InvestmentKey = tuple[str, str, date]


@dataclass(frozen=True)
class StoredAccount:
    """An account as IntelBook has it. A blank cell in the file keeps these values."""

    account_type: str
    has_product: bool
    status: str
    opened_on: date | None = None
    closed_on: date | None = None


@dataclass(frozen=True)
class FeeStarts:
    """When the open fee terms of an investment began; None where it has none of its own."""

    manager: date | None = None
    crest: date | None = None


@dataclass(frozen=True)
class KnownCodes:
    """Codes already in IntelBook. `*_elsewhere` are codes that exist only under another client
    (so a reference to one is 'belongs to another client', not 'not found')."""

    accounts: frozenset[str] = frozenset()
    holders: frozenset[str] = frozenset()
    accounts_elsewhere: frozenset[str] = frozenset()
    holders_elsewhere: frozenset[str] = frozenset()
    stored: Mapping[str, StoredAccount] = field(default_factory=dict)  # this client's, by code
    products: frozenset[str] | None = None  # `product_key` of each; None: not known, not checked
    closed_products: frozenset[str] = frozenset()
    fee_starts: Mapping[InvestmentKey, FeeStarts] = field(default_factory=dict)


@dataclass(frozen=True)
class Limits:
    max_snapshot_age_days: int = 370


@dataclass
class _Run:
    result: ReadResult
    known: KnownCodes
    today: date
    limits: Limits
    issues: list[Issue] = field(default_factory=list)

    def add(
        self, code: str, level: str, message: str, sheet: str, row: int | None,
        column: str | None = None,
    ) -> None:  # fmt: skip
        self.issues.append(
            Issue(code, level, message, sheet=sheet, row=row, column=column)  # type: ignore[arg-type]
        )


def isin_check_digit_ok(isin: str) -> bool:
    """ISO 6166: letters become 10 to 35, then the Luhn check over all the digits."""
    if not ISIN_SHAPE.fullmatch(isin):
        return False
    digits = "".join(str(int(ch, 36)) for ch in isin)
    total = 0
    for index, ch in enumerate(reversed(digits)):
        n = int(ch)
        if index % 2 == 1:
            n *= 2
            n = n - 9 if n > 9 else n
        total += n
    return total % 10 == 0


def _code(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):  # 119551, 119551.0 and 1.19551E+5 are one code
        value = format(value.normalize(), "f")
    text = str(value).strip().upper()
    return text or None


def product_key(name: Any) -> str:
    """How the review and the commit find a product by its name: cleaned as a cell is read, so a
    name saved with two spaces is still found."""
    return name_key(name)


def written_cleanly(name: str) -> bool:
    """Of products whose names have one `product_key`, a cell means the one written cleanly."""
    return name == clean_text(name)


def _when(value: date) -> str:
    return value.strftime("%d-%b-%Y")


def _masked(pan: str) -> str:
    """A PAN typed wrongly may still be nearly right, so the message never repeats it whole."""
    return "X" * max(len(pan) - 4, 0) + pan[-4:]


def _failed(run: _Run, sheet: Sheet, row: Row, key: str) -> bool:
    """The reader already reported this cell (it could not be read), so it is not also 'missing'."""
    return (sheet.name, row.number, sheet.column(key).header) in run.result.failed_cells


def _rows(run: _Run, sheet: Sheet) -> list[Row]:
    return run.result.sheets.get(sheet.name, [])


def referenced_codes(result: ReadResult) -> tuple[set[str], set[str]]:
    """(account codes, holder codes) the file mentions, so the caller looks up only those."""
    accounts: set[str] = set()
    holders: set[str] = set()
    if result.spec is None:
        return accounts, holders
    for sheet in result.spec.spec.sheets:
        for row in result.sheets.get(sheet.name, []):
            if (code := _code(row.values.get("account_code"))) is not None:
                accounts.add(code)
            if (code := _code(row.values.get("holder_code"))) is not None:
                holders.add(code)
    return accounts, holders


def validate(
    result: ReadResult, known: KnownCodes, today: date, limits: Limits | None = None
) -> list[Issue]:
    """Every rule in this module, over every sheet the reader could read."""
    if result.spec is None or not result.structure_ok:
        return []
    run = _Run(result, known, today, limits or Limits())
    sheets = result.spec.spec.sheets
    _duplicate_keys(run, sheets)
    _references(run, sheets)
    _dates(run, sheets)
    _holders(run, sheets)
    _accounts(run, sheets)
    _products(run, sheets)
    _pms_summaries(run, sheets)
    _investments(run, sheets)
    _isins(run, sheets)
    _duplicate_lines(run, sheets)
    _fx(run, sheets)
    _plans(run, sheets)
    return run.issues


# --- codes -----------------------------------------------------------------------------------


def _codes_in(run: _Run, sheets: list[Sheet], key: str) -> dict[str, list[int]]:
    """Rows of the sheet whose key is `key` (Holders by holder_code, Accounts by account_code)."""
    found: dict[str, list[int]] = defaultdict(list)
    for sheet in sheets:
        if sheet.apply == "upsert_by_key" and sheet.key == [key]:
            for row in _rows(run, sheet):
                code = _code(row.values.get(key))
                if code:
                    found[code].append(row.number)
    return found


def _duplicate_keys(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if not (sheet.apply == "upsert_by_key" and len(sheet.key) == 1):
            continue
        if sheet.key[0] not in ("holder_code", "account_code"):
            continue
        seen: dict[str, list[int]] = defaultdict(list)
        for row in _rows(run, sheet):
            code = _code(row.values.get(sheet.key[0]))
            if code:
                seen[code].append(row.number)
        for code, numbers in seen.items():
            if len(numbers) > 1:
                where = ", ".join(str(n) for n in numbers[:8])
                more = f" and {len(numbers) - 8} more" if len(numbers) > 8 else ""
                run.add(
                    "E-212",
                    "error",
                    f"{sheet.name}: '{shown(code)}' appears twice (rows {where}{more}).",
                    sheet.name,
                    numbers[1],
                )


def _references(run: _Run, sheets: list[Sheet]) -> None:
    """§10.2 step 8: a code is looked up in the file first, then in the database."""
    in_file_holders = set(_codes_in(run, sheets, "holder_code"))
    in_file_accounts = set(_codes_in(run, sheets, "account_code"))
    for sheet in sheets:
        keys = {c.key for c in sheet.columns}
        own_holders = sheet.apply == "upsert_by_key" and sheet.key == ["holder_code"]
        own_accounts = sheet.apply == "upsert_by_key" and sheet.key == ["account_code"]
        for row in _rows(run, sheet):
            if "account_code" in keys and not own_accounts:
                code = _code(row.values.get("account_code"))
                if code and code not in in_file_accounts and code not in run.known.accounts:
                    if code in run.known.accounts_elsewhere:
                        run.add(
                            "E-208",
                            "error",
                            f"{sheet.name} row {row.number}: '{shown(code)}' belongs to "
                            "another client.",
                            sheet.name,
                            row.number,
                        )
                    else:
                        run.add(
                            "E-206",
                            "error",
                            f"{sheet.name} row {row.number}: Account Code '{shown(code)}' not "
                            "found. Add it to the Accounts sheet first.",
                            sheet.name,
                            row.number,
                        )
            if "holder_code" in keys and not own_holders:
                code = _code(row.values.get("holder_code"))
                if code and code not in in_file_holders and code not in run.known.holders:
                    if code in run.known.holders_elsewhere:
                        run.add(
                            "E-208",
                            "error",
                            f"{sheet.name} row {row.number}: '{shown(code)}' belongs to "
                            "another client.",
                            sheet.name,
                            row.number,
                        )
                    else:
                        run.add(
                            "E-207",
                            "error",
                            f"{sheet.name} row {row.number}: Holder Code '{shown(code)}' not "
                            "found. Add it to the Holders sheet first.",
                            sheet.name,
                            row.number,
                        )


# --- dates -----------------------------------------------------------------------------------


def _dates(run: _Run, sheets: list[Sheet]) -> None:
    oldest = run.today - timedelta(days=run.limits.max_snapshot_age_days)
    for sheet in sheets:
        keys = {c.key for c in sheet.columns}
        for row in _rows(run, sheet):
            for key in ("as_of_date", "date"):
                if key not in keys or sheet.apply not in (
                    "holdings_snapshot",
                    "upsert_by_key",
                ):
                    continue
                value = row.values.get(key)
                if not isinstance(value, date):
                    continue
                if value > run.today:
                    run.add(
                        "E-210",
                        "error",
                        f"{sheet.name} row {row.number}: date {_when(value)} is in the future.",
                        sheet.name,
                        row.number,
                    )
                elif key == "as_of_date" and value < oldest:
                    run.add(
                        "W-211",
                        "warning",
                        f"{sheet.name} row {row.number}: As-of Date {_when(value)} is more "
                        "than a year old.",
                        sheet.name,
                        row.number,
                    )


# --- holders and accounts --------------------------------------------------------------------


def _label(run: _Run, sheet: Sheet, key: str, value: str) -> str:
    """The dropdown text for a stored value (individual -> Individual)."""
    if run.result.spec is None:
        return value
    value_list = run.result.spec.spec.lists.get(sheet.column(key).list or "")
    if value_list is None:
        return value
    return next((v.label for v in value_list.values if v.value == value), value)


def _holders(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if not (sheet.apply == "upsert_by_key" and sheet.key == ["holder_code"]):
            continue
        pattern = sheet.column("pan").pattern
        for row in _rows(run, sheet):
            pan = _code(row.values.get("pan"))
            if pan and pattern and not re.fullmatch(pattern, pan):
                run.add(
                    "E-214",
                    "error",
                    f"{sheet.name} row {row.number}: PAN '{_masked(pan)}' is not valid.",
                    sheet.name,
                    row.number,
                )
                continue
            holder_type = row.values.get("holder_type")
            if (
                pan
                and isinstance(holder_type, str)
                and not pan.startswith("X")  # the masked form a pre-filled file carries
                and not pan_matches_type(pan, holder_type)
            ):
                run.add(
                    "W-121",
                    "warning",
                    f"{sheet.name} row {row.number}: PAN type does not match Holder Type "
                    f"{_label(run, sheet, 'holder_type', holder_type)}.",
                    sheet.name,
                    row.number,
                )


def _accounts(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if not (sheet.apply == "upsert_by_key" and sheet.key == ["account_code"]):
            continue
        for row in _rows(run, sheet):
            status = row.values.get("status")
            if (
                isinstance(status, str)
                and status.casefold() == "closed"
                and row.values.get("closed_on") is None
                and not _failed(run, sheet, row, "closed_on")
            ):
                run.add(
                    "E-215",
                    "error",
                    f"{sheet.name} row {row.number}: Closed On is required when Status = Closed.",
                    sheet.name,
                    row.number,
                )
            _account_as_saved(run, sheet, row)


# Reported only for rows the commit would write (PLAN.md §11.2).
AS_SAVED = frozenset({"E-216", "E-217", "E-218", "E-219", "E-222", "E-223", "E-242"})


def _account_as_saved(run: _Run, sheet: Sheet, row: Row) -> None:
    """What `services/accounts.py` refuses to save: the row laid over the account IntelBook has."""
    keys = ("account_type", "product", "status", "opened_on", "closed_on")
    if any(_failed(run, sheet, row, key) for key in keys):
        return
    v, where = row.values, f"{sheet.name} row {row.number}"
    old = run.known.stored.get(_code(v.get("account_code")) or "")

    def add(code: str, text: str) -> None:
        run.add(code, "error", f"{where}: {text}", sheet.name, row.number)

    kind = v.get("account_type") or (old.account_type if old else None)
    if kind == "pms" and not v.get("product") and not (old and old.has_product):
        add("E-216", "Product is required for a PMS account.")
    status = v.get("status") or (old.status if old else "active")
    opened = v.get("opened_on") or (old.opened_on if old else None)
    closed = v.get("closed_on") or (old.closed_on if old else None)
    if status == "active" and closed is not None:
        if old is not None and old.status == "closed":
            add("E-217", "this account is closed in IntelBook. Reopen it in the portal first.")
        else:
            add(
                "E-217",
                "an Active account cannot have a Closed On date. Set Status to Closed, or "
                "clear the date.",
            )
    for label, day in (("Opened On", opened), ("Closed On", closed)):
        if isinstance(day, date) and day > run.today:
            add("E-218", f"{label} {_when(day)} is in the future.")
    if isinstance(opened, date) and isinstance(closed, date) and closed < opened:
        add("E-218", "Closed On is before Opened On.")


def _products(run: _Run, sheets: list[Sheet]) -> None:
    if run.known.products is None:
        return
    for sheet in sheets:
        if all(c.key != "product" for c in sheet.columns):
            continue
        for row in _rows(run, sheet):
            name = row.values.get("product")
            if name and product_key(name) not in run.known.products:
                run.add(
                    "E-219",
                    "error",
                    f"{sheet.name} row {row.number}: product '{shown(str(name))}' is not in "
                    "IntelBook. Choose one from the list, or ask an Admin to add it.",
                    sheet.name,
                    row.number,
                )


def _pms_summaries(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if not (sheet.apply == "upsert_by_key" and sheet.key == ["account_code", "as_of_date"]):
            continue
        seen: dict[tuple[str, date], list[int]] = defaultdict(list)
        for row in _rows(run, sheet):
            code, day = _code(row.values.get("account_code")), row.values.get("as_of_date")
            if code and isinstance(day, date):
                seen[(code, day)].append(row.number)
        for (code, day), numbers in seen.items():
            if len(numbers) > 1:
                where = ", ".join(str(n) for n in numbers[:8])
                more = f" and {len(numbers) - 8} more" if len(numbers) > 8 else ""
                count = "two" if len(numbers) == 2 else f"{len(numbers):,}"
                run.add(
                    "E-241",
                    "error",
                    f"{sheet.name} rows {where}{more}: {count} summaries for {shown(code)} on "
                    f"{_when(day)}. Keep one.",
                    sheet.name,
                    numbers[1],
                )


# --- products & fees -------------------------------------------------------------------------


def _investment_key(row: Row) -> InvestmentKey | None:
    code, start = _code(row.values.get("account_code")), row.values.get("start_date")
    product = product_key(row.values.get("product"))
    return (code, product, start) if code and product and isinstance(start, date) else None


def _investments(run: _Run, sheets: list[Sheet]) -> None:
    """What `services/investments.py` and `services/fees.py` refuse to save, from the file alone."""
    for sheet in sheets:
        if sheet.apply != "upsert_investment":
            continue
        letters = {c.key: get_column_letter(n) for n, c in enumerate(sheet.columns, start=1)}
        seen: dict[InvestmentKey, list[Row]] = defaultdict(list)
        for row in _rows(run, sheet):
            where = f"{sheet.name} row {row.number}"
            start, end = row.values.get("start_date"), row.values.get("end_date")
            if isinstance(start, date) and isinstance(end, date) and end < start:
                run.add(
                    "E-222", "error", f"{where}: End Date is before Start Date.",
                    sheet.name, row.number, sheet.column("end_date").header,
                )  # fmt: skip
            for key in (*MANAGER_FEES, CREST_FEE):
                value = row.values.get(key)
                if isinstance(value, Decimal) and not 0 <= value <= HUNDRED:
                    run.add(
                        "E-223", "error",
                        f"{where} col {letters[key]}: must be between 0 and 100.",
                        sheet.name, row.number, sheet.column(key).header,
                    )  # fmt: skip
            if (found := _investment_key(row)) is not None:
                seen[found].append(row)
        for (code, _, start), rows in seen.items():
            if len(rows) > 1:
                numbers = ", ".join(str(r.number) for r in rows[:8])
                more = f" and {len(rows) - 8} more" if len(rows) > 8 else ""
                times = "twice" if len(rows) == 2 else f"{len(rows):,} times"
                product = shown(str(rows[0].values["product"]))
                # On every row of them, so it stays when any one of them changes something.
                for row in rows:
                    run.add(
                        "E-242",
                        "error",
                        f"{sheet.name} rows {numbers}{more}: {shown(code)} in '{product}' from "
                        f"{_when(start)} appears {times}. Keep one.",
                        sheet.name,
                        row.number,
                    )


def investment_changes(
    result: ReadResult,
    known: KnownCodes,
    changes: Collection[tuple[int | None, str, Collection[str]]],
) -> list[Issue]:
    """E-221 and E-224: these depend on what a row changes, so they follow the change set.
    `changes`: row number, change type and changed columns of each Products & Fees row."""
    if result.spec is None:
        return []
    out: list[Issue] = []
    for sheet in result.spec.spec.sheets:
        if sheet.apply != "upsert_investment":
            continue
        rows = {r.number: r for r in result.sheets.get(sheet.name, [])}
        seen: set[InvestmentKey] = set()
        for number, kind, changed in changes:
            row = rows.get(number or 0)
            key = _investment_key(row) if row else None
            if row is None or key is None or key in seen:
                continue  # a second row for one investment is E-242
            seen.add(key)
            where = f"{sheet.name} row {row.number}"
            if kind == "added" and key[1] in known.closed_products:
                out.append(
                    Issue(
                        "E-221",
                        "error",
                        f"{where}: product '{shown(str(row.values['product']))}' is closed in "
                        "IntelBook. Ask an Admin to reopen it, or remove the row.",
                        sheet=sheet.name,
                        row=row.number,
                        column=sheet.column("product").header,
                    )
                )
            effective, terms = row.values.get("effective_from"), known.fee_starts.get(key)
            if kind != "updated" or terms is None or not isinstance(effective, date):
                continue
            starts = [
                start
                for start, columns in (
                    (terms.manager, {*MANAGER_FEES, "high_water_mark"}),
                    (terms.crest, {CREST_FEE}),
                )
                if start is not None and columns & set(changed) and effective <= start
            ]
            if starts:
                out.append(
                    Issue(
                        "E-224",
                        "error",
                        f"{where}: Effective From must be after {_when(max(starts))}, when the "
                        "current fee terms start.",
                        sheet=sheet.name,
                        row=row.number,
                        column=sheet.column("effective_from").header,
                    )
                )
    return out


# --- instruments (format only; matching comes later) -----------------------------------------


def _isins(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        keys = {c.key for c in sheet.columns}
        for row in _rows(run, sheet):
            for key in ("isin", "isin_or_ticker"):
                if key not in keys:
                    continue
                value = _code(row.values.get(key))
                if value is None:
                    continue
                # The Global sheet's column holds an ISIN or a ticker: only ISIN-shaped text is
                # checked, so "AAPL" is left for the matcher.
                if key == "isin_or_ticker" and not ISIN_SHAPE.fullmatch(value):
                    continue
                if not isin_check_digit_ok(value):
                    run.add(
                        "E-220",
                        "error",
                        f"{sheet.name} row {row.number}: ISIN '{shown(value)}' is not valid. "
                        "Leave blank if unknown.",
                        sheet.name,
                        row.number,
                    )


def _identity(sheet: Sheet, row: Row) -> tuple[str, bool] | None:
    """How a line names its instrument before matching: (identity, usable across sheets).
    An ISIN or an exchange / AMFI code means the same security on any sheet; a name is only
    compared inside its own sheet."""
    for key in ("isin", "isin_or_ticker"):
        value = _code(row.values.get(key))
        if value and (key == "isin" or ISIN_SHAPE.fullmatch(value)):
            return f"isin:{value}", True
    for key in ("exchange_symbol", "amfi_code"):
        value = _code(row.values.get(key))
        if value:
            return f"code:{value}", True
    name = row.values.get("instrument_name")
    if isinstance(name, str):
        text = re.sub(r"[^0-9a-z]+", " ", name.casefold()).strip()
        if text:
            return f"name:{sheet.name}:{text}", False
    return None


def _duplicate_lines(run: _Run, sheets: list[Sheet]) -> None:
    """E-240: one instrument twice for one account and date. Two fund lines with different folios,
    and two cash lines with a different maturity date or description, are different lines."""
    first: dict[tuple[str, date, str, str], tuple[str, int]] = {}
    for sheet in sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        for row in _rows(run, sheet):
            account = _code(row.values.get("account_code"))
            as_of = row.values.get("as_of_date")
            who = _identity(sheet, row)
            if account is None or not isinstance(as_of, date) or who is None:
                continue
            slot = slot_of(
                sheet.name,
                row.values.get("folio"),
                row.values.get("maturity_date"),
                row.values.get("instrument_name"),
            )
            key = (account, as_of, who[0], slot)
            if key not in first:
                first[key] = (sheet.name, row.number)
                continue
            other_sheet, other_row = first[key]
            name = shown(row.values.get("instrument_name") or "this instrument")
            where = (
                f"{sheet.name} rows {other_row}, {row.number}"
                if other_sheet == sheet.name
                else f"{other_sheet} row {other_row} and {sheet.name} row {row.number}"
            )
            run.add(
                "E-240",
                "error",
                f"{where}: {name} appears twice for {shown(account)} on {_when(as_of)}. "
                "Combine them.",
                sheet.name,
                row.number,
            )


# --- currency --------------------------------------------------------------------------------


def _fx(run: _Run, sheets: list[Sheet]) -> None:
    """E-260: a foreign-currency row without an FX rate. A rate of 0 or below is E-209 from the
    reader (the spec gives the column a minimum), and a missing rate on a required column is
    E-201, so neither is repeated here."""
    for sheet in sheets:
        keys = {c.key for c in sheet.columns}
        if not {"currency", "fx_rate"} <= keys or sheet.column("fx_rate").required:
            continue
        for row in _rows(run, sheet):
            currency = _code(row.values.get("currency"))
            if currency is None or currency == "INR" or row.values.get("fx_rate") is not None:
                continue
            if _failed(run, sheet, row, "fx_rate"):
                continue
            run.add(
                "E-260",
                "error",
                f"{sheet.name} row {row.number}: FX Rate to INR is required for {shown(currency)}.",
                sheet.name,
                row.number,
            )


# --- allocation plan -------------------------------------------------------------------------


def _plans(run: _Run, sheets: list[Sheet]) -> None:
    for sheet in sheets:
        if sheet.apply != "allocation_plan_version":
            continue
        totals: dict[tuple[str, date], list[Row]] = defaultdict(list)
        for row in _rows(run, sheet):
            if (
                row.values.get("target_amount_cr") is None
                and row.values.get("target_pct") is None
                and not _failed(run, sheet, row, "target_amount_cr")
                and not _failed(run, sheet, row, "target_pct")
            ):
                run.add(
                    "E-230",
                    "error",
                    f"{sheet.name} row {row.number}: give a Target Amount or a Target %.",
                    sheet.name,
                    row.number,
                )
            name, when = row.values.get("plan_name"), row.values.get("plan_date")
            if isinstance(name, str) and isinstance(when, date):
                totals[(name.casefold(), when)].append(row)
        for rows in totals.values():
            name = rows[0].values["plan_name"]
            # A plan with some lines in amounts only cannot be totalled in percent.
            if any(r.values.get("target_pct") is None for r in rows):
                continue
            total = sum((r.values["target_pct"] for r in rows), Decimal(0))
            if abs(total - HUNDRED) > PLAN_TOTAL_TOLERANCE:
                run.add(
                    "W-231",
                    "warning",
                    f"Plan '{shown(name)}' targets add up to {total.normalize():f}%.",
                    sheet.name,
                    rows[0].number,
                )
