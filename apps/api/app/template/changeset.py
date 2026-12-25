"""The staged change set for the holdings sheets (PLAN.md §10.5) and the reasonableness checks
that need the previous snapshot (§11.3: W-301 to W-309, W-314, I-401).

Pure: the caller passes the rows of the file, how each line matched, and the snapshot each
account is compared with; it gets back the changes to stage, one batch per account and as-of
date with its before and after totals, and the issues. Nothing here touches the database.

Per account and as-of date, P is the current snapshot for that date, else the latest current
snapshot before it. A line whose instrument is not in P is Added; in P with any differing field,
Updated; identical, Unchanged. An instrument in P that the file does not mention (or gives with
a quantity of 0) is Removed. A line that is not matched to an instrument yet is staged as Added
with no target; once it is decided (week 5) the change set is built again with the decision.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Context, Decimal, InvalidOperation
from typing import Any, Literal

from app.template.holdingline import ALSO_COMPARED, CORE, NOT_COMPARED, slot_of
from app.template.matcher import Candidate, LineMatch, Scored
from app.template.reader import Issue, ReadResult, Row, shown
from app.template.sheetdiff import StagedRow

ChangeType = Literal["added", "updated", "unchanged", "removed"]
BATCH_SHEET = "Holdings"  # a batch spans the holdings sheets: one account, one date
PMS_SHEETS = ("Equity", "Cash & Others")  # what a PMS Summary total is checked against
LISTED_SHEETS = ("Equity", "ETFs", "REITs & InvITs")  # W-306 is about listed instruments
LAKH = (Decimal(50_000), Decimal(200_000))  # W-305: a value off by a factor in this range
ZERO = Decimal(0)
HUNDRED = Decimal(100)
DIGITS = Context(prec=15)  # what two numbers in `extra` are compared to
# The fields a change compares, and the decimal places the database keeps for each.
SCALE = {
    "quantity": 8,
    "avg_cost": 8,
    "price": 8,
    "invested": 4,
    "market_value": 4,
    "fx_rate": 6,
}
COMPARED = (*SCALE, "currency", "is_advised")


@dataclass(frozen=True)
class Tolerances:
    qty_price_pct: Decimal = Decimal(1)
    pms_pct: Decimal = Decimal("0.5")
    pms_abs_inr: Decimal = Decimal(1000)
    value_move_pct: Decimal = Decimal(20)
    account_move_pct: Decimal = Decimal(30)


@dataclass(frozen=True)
class PriorLine:
    id: uuid.UUID
    instrument_id: uuid.UUID
    name: str
    sheet: str | None
    asset_class: str | None
    values: Mapping[str, Any]  # the COMPARED fields
    market_value_inr: Decimal | None
    invested_inr: Decimal | None
    slot: str = ""  # folio or maturity date: tells two lines of one instrument apart
    # The sheet's other columns, as stored: `extra`, and the line's ALSO_COMPARED fields.
    extra: Mapping[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return f"{self.instrument_id}|{self.slot}" if self.slot else str(self.instrument_id)


@dataclass(frozen=True)
class Prior:
    snapshot_id: uuid.UUID
    as_of_date: date
    invested_inr: Decimal | None
    market_value_inr: Decimal | None
    lines: Mapping[str, PriorLine]  # by PriorLine.key: the instrument, and its slot if any


@dataclass(frozen=True)
class AccountInfo:
    account_id: uuid.UUID | None = None
    holder_code: str | None = None
    is_advised: bool | None = None


@dataclass
class StagedChange:
    sheet: str
    row: int | None
    account_code: str
    as_of_date: date
    natural_key: str
    change_type: ChangeType
    target_id: uuid.UUID | None = None
    old_values: dict[str, Any] | None = None
    new_values: dict[str, Any] | None = None
    changed_fields: list[str] | None = None
    match: LineMatch | None = None


@dataclass
class StagedBatch:
    account_code: str
    as_of_date: date
    account_id: uuid.UUID | None
    rows_parsed: int = 0
    rows_matched: int = 0
    rows_failed: int = 0
    invested_before: Decimal | None = None
    invested_after: Decimal | None = ZERO  # None when no line gave an amount to add up
    value_before: Decimal | None = None
    value_after: Decimal | None = ZERO


@dataclass
class ChangeSet:
    batches: list[StagedBatch] = field(default_factory=list)
    changes: list[StagedChange] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    # Issues about a change that has no row of its own (W-304 and the removed line it is about).
    links: list[tuple[Issue, StagedChange]] = field(default_factory=list)
    # The other sheets (Client, Holders, Accounts, ...), staged by key.
    others: list[StagedRow] = field(default_factory=list)
    # Rows (sheet, row) with quantity 0 of something that is not held: nothing is stored, so
    # nobody has to decide which instrument they are.
    closed: set[tuple[str, int]] = field(default_factory=set)


@dataclass
class _Line:
    """A parsed holding row, ready to compare."""

    sheet: str
    row: int
    account_code: str
    as_of: date
    name: str
    match: LineMatch | None
    values: dict[str, Any]
    invested: Decimal | None
    invested_inr: Decimal | None
    value_inr: Decimal | None
    derived: bool  # invested was worked out as Qty x Avg Cost (I-401)
    listed: bool | None
    instrument: Candidate | None
    slot: str = ""  # folio, or maturity date and description: see slot_of
    extra: dict[str, Any] = field(default_factory=dict)  # the same columns in the file

    @property
    def created(self) -> bool:
        """The person chose to create a new instrument for this line."""
        return self.instrument is None and self.match is not None and self.match.status == "created"

    @property
    def unresolved(self) -> bool:
        return self.instrument is None and not self.created

    @property
    def key(self) -> str:
        if self.instrument is not None:
            return f"{self.instrument.id}|{self.slot}" if self.slot else str(self.instrument.id)
        return f"{'new' if self.created else 'unmatched'}:{self.sheet}:{self.row}"


# --- values ----------------------------------------------------------------------------------


def _q(key: str, value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    try:
        return value.quantize(Decimal(1).scaleb(-SCALE[key]), rounding=ROUND_HALF_UP)
    except InvalidOperation:  # too many digits for the database column: compared as it is
        return value


def _num(value: Any) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    return value.isoformat()[:10] if isinstance(value, date) else value


def as_json(values: Mapping[str, Any]) -> dict[str, Any]:
    return {k: _json(v) for k, v in values.items()}


def _money(value: Decimal) -> str:
    return f"{value:,.2f}"


def _pct(value: Decimal) -> str:
    return f"{value:,.1f}"


def _parse(
    sheet: str, row: Row, accounts: Mapping[str, AccountInfo], match: LineMatch | None
) -> _Line | None:
    values = row.values
    code = values.get("account_code")
    as_of = values.get("as_of_date")
    if not isinstance(code, str) or not isinstance(as_of, date):
        return None
    code = code.strip().upper()
    quantity, avg_cost = _num(values.get("quantity")), _num(values.get("avg_cost"))
    invested = _num(values.get("invested"))
    derived = False
    if invested is None and quantity is not None and avg_cost is not None:
        invested, derived = quantity * avg_cost, True
    currency = values.get("currency") or "INR"
    given_fx = _num(values.get("fx_rate"))
    fx = given_fx or Decimal(1)
    # A foreign amount with no rate cannot be put in rupees: it stays out of the INR totals.
    in_rupees = given_fx is not None or currency == "INR" or sheet == "Cash & Others"
    if sheet == "Cash & Others":
        fx = Decimal(1)  # these amounts are rupees whatever the currency column says
    market = _num(values.get("market_value"))
    advised = values.get("is_advised")
    if not isinstance(advised, bool):
        advised = (accounts.get(code) or AccountInfo()).is_advised
    compared = {
        "quantity": quantity,
        "avg_cost": avg_cost,
        "price": _num(values.get("price")),
        "invested": invested,
        "market_value": market,
        "fx_rate": fx,
        "currency": currency,
        "is_advised": advised,
    }
    listed = values.get("is_listed")
    return _Line(
        sheet=sheet,
        row=row.number,
        account_code=code,
        as_of=as_of,
        name=str(values.get("instrument_name") or "").strip(),
        match=match,
        values=compared,
        invested=invested,
        invested_inr=invested * fx if invested is not None and in_rupees else None,
        value_inr=market * fx if market is not None and in_rupees else None,
        derived=derived,
        listed=listed if isinstance(listed, bool) else None,
        instrument=match.instrument if match is not None else None,
        slot=slot_of(
            sheet, values.get("folio"), values.get("maturity_date"), values.get("instrument_name")
        ),
        extra=_others(values),
    )


def _others(values: Mapping[str, Any]) -> dict[str, Any]:
    """The columns of the row that are compared one by one, besides the amounts."""
    out = {
        k: v
        for k, v in values.items()
        if k in ALSO_COMPARED or (k not in CORE and k not in NOT_COMPARED)
    }
    realised = out.get("realised_pnl_reported")
    if isinstance(realised, Decimal):  # compared at the digits the database keeps
        out["realised_pnl_reported"] = _q("invested", realised)
    return out


def _same_extra(stored: Any, value: Any) -> bool:
    """A stored `extra` value (JSON) against the file's. Blank and missing agree, and so do
    two ways to write one number."""
    if stored in (None, "") or value in (None, ""):
        return stored in (None, "") and value in (None, "")
    if isinstance(value, Decimal):
        try:  # Excel keeps about 15 digits, so a number can come back a little different
            return DIGITS.plus(Decimal(str(stored))) == DIGITS.plus(value)
        except InvalidOperation:
            return False
    return bool(stored == _json(value))


def _comparable(values: Mapping[str, Any], keys: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key in keys:
        value = values.get(key)
        out[key] = _q(key, value) if key in SCALE else value
    return out


# --- the build -------------------------------------------------------------------------------


def build_change_set(
    result: ReadResult,
    matches: Sequence[LineMatch],
    accounts: Mapping[str, AccountInfo],
    priors: Mapping[tuple[str, date], Prior | None],
    tolerances: Tolerances = Tolerances(),
) -> ChangeSet:
    """Stage the holdings of the file. `priors` has an entry for every (account code, as-of date)
    the file mentions: the snapshot to compare with, or None when there is none."""
    spec = result.spec.spec if result.spec else None
    out = ChangeSet()
    if spec is None:
        return out
    by_row = {(m.sheet, m.row): m for m in matches}
    groups: dict[tuple[str, date], list[_Line]] = defaultdict(list)
    failed_rows: dict[tuple[str, date], list[_Line]] = defaultdict(list)
    failed_at = {(s, r) for s, r, _ in result.failed_cells}
    columns: dict[str, set[str]] = {}
    for sheet in spec.sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        columns[sheet.name] = {c.key for c in sheet.columns}
        for row in result.sheets.get(sheet.name, []):
            line = _parse(sheet.name, row, accounts, by_row.get((sheet.name, row.number)))
            if line is None:
                continue
            if (sheet.name, row.number) in failed_at:
                failed_rows[(line.account_code, line.as_of)].append(line)
                continue
            groups[(line.account_code, line.as_of)].append(line)
    for key in sorted(groups.keys() | failed_rows.keys()):
        _stage_group(
            out,
            key,
            groups.get(key, []),
            failed_rows.get(key, []),
            accounts,
            priors.get(key),
            columns,
            tolerances,
            # In the order of the sheets: a stored spec does not keep the order of an object.
            {s.name: spec.sheet_asset_classes.get(s.name, []) for s in spec.sheets},
        )
    _overlap_checks(out, groups, accounts)
    _pms_checks(out, result, groups, tolerances)
    _not_advised(out, groups, accounts)
    _derived_note(out, groups)
    return out


def _stage_group(
    out: ChangeSet,
    key: tuple[str, date],
    lines: list[_Line],
    failed_lines: list[_Line],
    accounts: Mapping[str, AccountInfo],
    prior: Prior | None,
    columns: Mapping[str, set[str]],
    tol: Tolerances,
    allowed: Mapping[str, list[str]],
) -> None:
    code, as_of = key
    batch = StagedBatch(code, as_of, (accounts.get(code) or AccountInfo()).account_id)
    failed = len(failed_lines)
    batch.rows_parsed = len(lines) + failed
    batch.rows_failed = failed
    if prior is not None:
        batch.invested_before = prior.invested_inr
        batch.value_before = prior.market_value_inr
    # A row that could not be read still names an instrument: it is not a sale.
    seen: set[str] = {ln.key for ln in failed_lines if ln.instrument is not None}
    # While a row is not matched yet we cannot tell which held instrument it is, so nothing
    # is called removed; the change set is built again once the decisions are made (week 5).
    # A closed row needs no decision: what is held and not in the file is removed either way.
    pending = any(ln.unresolved and ln.values.get("quantity") != 0 for ln in lines) or any(
        ln.unresolved for ln in failed_lines
    )
    counted, invested_sum, value_sum = 0, ZERO, ZERO
    has_invested = has_value = False
    for line in lines:
        quantity = line.values.get("quantity")
        old = prior.lines.get(line.key) if prior and line.instrument else None
        if line.match is not None and line.match.status in ("matched", "suggested", "created"):
            batch.rows_matched += 1
        if quantity is not None and quantity == 0:  # a zero position is a sale, not a holding
            if old is not None:
                seen.add(line.key)
                out.changes.append(
                    _change(line, "removed", old, new=line.values, fields=None, columns=columns)
                )
            else:
                out.closed.add((line.sheet, line.row))
            continue
        counted += 1
        if line.invested_inr is not None:
            invested_sum += line.invested_inr
            has_invested = True
        if line.value_inr is not None:
            value_sum += line.value_inr
            has_value = True
        if old is None:
            out.changes.append(
                _change(line, "added", None, new=line.values, fields=None, columns=columns)
            )
        else:
            seen.add(line.key)
            keys = [
                k
                for k in COMPARED
                if (k in columns[line.sheet] or k in ("currency", "is_advised", "fx_rate"))
                and (k != "is_advised" or line.values.get("is_advised") is not None)
            ]
            before, after = _comparable(old.values, keys), _comparable(line.values, keys)
            changed = [k for k in keys if before[k] != after[k]]
            # Only the columns this file has: an older template says nothing about the others.
            more = [k for k, v in line.extra.items() if not _same_extra(old.extra.get(k), v)]
            change = _change(
                line, "updated" if changed or more else "unchanged", old,
                {**line.values, **{k: line.extra[k] for k in more}}, changed + more, columns,
            )  # fmt: skip
            if more:
                change.old_values = {
                    **(change.old_values or {}),
                    **{k: _json(old.extra.get(k)) for k in more},
                }
            out.changes.append(change)
            if prior is not None:
                _line_checks(out, line, old, prior, tol)
        _quantity_price(out, line, tol)
        _invested_zero(out, line)
    if prior is not None and not pending:
        for old_line in prior.lines.values():
            if old_line.key in seen:
                continue
            sheet = old_line.sheet or next(
                (n for n, classes in allowed.items() if old_line.asset_class in classes),
                BATCH_SHEET,
            )  # a removed line is shown on the sheet it would have been on
            removed = StagedChange(
                sheet=sheet,
                row=None,
                account_code=code,
                as_of_date=as_of,
                natural_key=old_line.key,
                change_type="removed",
                target_id=old_line.id,
                old_values={"instrument_name": old_line.name, **as_json(old_line.values)},
            )
            warning = Issue(
                "W-304",
                "warning",
                f"{code}: {shown(old_line.name)} was in the {prior.as_of_date:%d-%b-%Y} "
                "snapshot and is not in this file (will be shown as sold).",
                sheet=sheet,
            )
            out.changes.append(removed)
            out.issues.append(warning)
            out.links.append((warning, removed))
    # With lines but no amounts to add up, the total is unknown, not 0; with none left it is 0.
    batch.invested_after = invested_sum if has_invested or not counted else None
    batch.value_after = value_sum if has_value or not counted else None
    if not failed:  # a total that leaves out unreadable rows says nothing about the account
        _account_move(out, batch, prior, tol)
    out.batches.append(batch)


def _change(
    line: _Line,
    kind: ChangeType,
    old: PriorLine | None,
    new: Mapping[str, Any],
    fields: list[str] | None,
    columns: Mapping[str, set[str]],
) -> StagedChange:
    return StagedChange(
        sheet=line.sheet,
        row=line.row,
        account_code=line.account_code,
        as_of_date=line.as_of,
        natural_key=line.key,
        change_type=kind,
        target_id=old.id if old else None,
        old_values=as_json(old.values) if old else None,
        new_values={"instrument_name": line.name, **as_json(new)},
        changed_fields=fields or None,
        match=line.match,
    )


# --- the checks ------------------------------------------------------------------------------


def _place(line: _Line) -> str:
    return f"{line.sheet} row {line.row}"


def _quantity_price(out: ChangeSet, line: _Line, tol: Tolerances) -> None:
    """W-301."""
    quantity, price = line.values.get("quantity"), line.values.get("price")
    market = line.values.get("market_value")
    if quantity is None or price is None or not market:
        return
    product = quantity * price
    gap = abs(product - market) / abs(market) * HUNDRED
    if gap > tol.qty_price_pct:
        out.issues.append(
            Issue(
                "W-301",
                "warning",
                f"{_place(line)}: Qty × Price = {_money(product)} differs from Current Value "  # noqa: RUF001
                f"{_money(market)} by {_pct(gap)}%.",
                sheet=line.sheet,
                row=line.row,
                column="Current Value",
            )
        )


def _invested_zero(out: ChangeSet, line: _Line) -> None:
    """W-306."""
    market = line.values.get("market_value")
    if line.sheet not in LISTED_SHEETS or line.invested != ZERO or not market or market <= 0:
        return
    if line.listed is False:
        return
    out.issues.append(
        Issue(
            "W-306",
            "warning",
            f"{_place(line)}: Invested is 0.",
            sheet=line.sheet,
            row=line.row,
            column="Invested",
        )
    )


def _line_checks(
    out: ChangeSet, line: _Line, old: PriorLine, prior: Prior, tol: Tolerances
) -> None:
    """W-303 and W-305: this line's value against the same instrument in the snapshot."""
    before, after = old.market_value_inr, line.value_inr
    if not before or after is None or before <= 0 or after <= 0:
        return
    ratio = after / before
    if LAKH[0] <= ratio <= LAKH[1] or LAKH[0] <= 1 / ratio <= LAKH[1]:
        out.issues.append(
            Issue(
                "W-305",
                "warning",
                f"{_place(line)}: value looks like it was entered in lakh.",
                sheet=line.sheet,
                row=line.row,
                column="Current Value",
            )
        )
        return
    move = abs(ratio - 1) * HUNDRED
    if move > tol.value_move_pct:
        out.issues.append(
            Issue(
                "W-303",
                "warning",
                f"{_place(line)}: {shown(line.name)} value changed by {_pct(move)}% since "
                f"{prior.as_of_date:%d-%b-%Y}.",
                sheet=line.sheet,
                row=line.row,
                column="Current Value",
            )
        )


def _account_move(out: ChangeSet, batch: StagedBatch, prior: Prior | None, tol: Tolerances) -> None:
    """W-307."""
    before, after = batch.value_before, batch.value_after
    if prior is None or not before or before <= 0 or after is None:
        return
    move = abs(after - before) / before * HUNDRED
    if move > tol.account_move_pct:
        out.issues.append(
            Issue(
                "W-307",
                "warning",
                f"Account {batch.account_code}: total value changed by {_pct(move)}%.",
            )
        )


def _iname(line: _Line) -> str:
    return shown(line.instrument.name) if line.instrument is not None else line.name


def _overlap_checks(
    out: ChangeSet,
    groups: Mapping[tuple[str, date], list[_Line]],
    accounts: Mapping[str, AccountInfo],
) -> None:
    """W-308 (one instrument in two accounts) and W-309 (different average cost for one holder)."""
    held: dict[uuid.UUID, dict[str, _Line]] = defaultdict(dict)
    by_holder: dict[tuple[uuid.UUID, str, date], dict[str, _Line]] = defaultdict(dict)
    for (code, as_of), lines in groups.items():
        for line in lines:
            if line.instrument is None or line.values.get("quantity") == 0:
                continue
            held[line.instrument.id].setdefault(code, line)
            holder = (accounts.get(code) or AccountInfo()).holder_code
            if holder is not None:
                by_holder[(line.instrument.id, holder, as_of)].setdefault(code, line)
    for per_account in held.values():
        if len(per_account) > 1:
            names = sorted(per_account)
            name = _iname(next(iter(per_account.values())))
            where = ", ".join(names[:-1]) + f" and {names[-1]}"
            out.issues.append(
                Issue("W-308", "warning", f"{name} is held in {where}. Overlap is tracked.")
            )
    for per_account in by_holder.values():
        costs = {c: _q("avg_cost", ln.values.get("avg_cost")) for c, ln in per_account.items()}
        known = {c: v for c, v in costs.items() if v is not None}
        if len(set(known.values())) > 1:
            (a, x), (b, y) = next(
                (p, q) for p in known.items() for q in known.items() if p[1] != q[1]
            )
            name = _iname(next(iter(per_account.values())))
            out.issues.append(
                Issue(
                    "W-309",
                    "warning",
                    f"{name}: average cost differs between {a} ({_money(x)}) and "
                    f"{b} ({_money(y)}).",
                )
            )


def _pms_checks(
    out: ChangeSet,
    result: ReadResult,
    groups: Mapping[tuple[str, date], list[_Line]],
    tol: Tolerances,
) -> None:
    """W-302: the file's PMS Summary total against the Equity and Cash & Others lines."""
    for row in result.sheets.get("PMS Summary", []):
        code, as_of = row.values.get("account_code"), row.values.get("as_of_date")
        total = _num(row.values.get("total_value"))
        if not isinstance(code, str) or not isinstance(as_of, date) or total is None:
            continue
        code = code.strip().upper()
        lines = [ln for ln in groups.get((code, as_of), []) if ln.sheet in PMS_SHEETS]
        if not lines:
            continue
        held = sum((ln.value_inr or ZERO for ln in lines), ZERO)
        gap = abs(held - total)
        if total and gap / abs(total) * HUNDRED > tol.pms_pct and gap > tol.pms_abs_inr:
            out.issues.append(
                Issue(
                    "W-302",
                    "warning",
                    f"Account {code}: holdings total {_money(held)} differs from PMS Summary "
                    f"{_money(total)} by {_money(gap)}. Check for double counting or missing "
                    "cash lines.",
                    sheet="PMS Summary",
                    row=row.number,
                )
            )


def _not_advised(
    out: ChangeSet,
    groups: Mapping[tuple[str, date], list[_Line]],
    accounts: Mapping[str, AccountInfo],
) -> None:
    """W-314: lines marked not advised in an advised account, which the advised totals leave
    out. One per account; a file with several dates counts the latest one."""
    latest: dict[str, date] = {}
    for code, as_of in groups:
        latest[code] = max(as_of, latest.get(code, as_of))
    for code, as_of in sorted(latest.items()):
        if not (accounts.get(code) or AccountInfo()).is_advised:
            continue
        n = sum(1 for ln in groups[(code, as_of)] if ln.values.get("is_advised") is False)
        if n:
            lines = "line" if n == 1 else "lines"
            out.issues.append(
                Issue("W-314", "warning", f"{n:,} non-advised {lines} in advised account {code}.")
            )


def _derived_note(out: ChangeSet, groups: Mapping[tuple[str, date], list[_Line]]) -> None:
    """I-401, once per sheet: a note per row would bury the file's real issues."""
    counts: dict[str, int] = defaultdict(int)
    for lines in groups.values():
        for line in lines:
            if line.derived:
                counts[line.sheet] += 1
    for sheet, n in sorted(counts.items()):
        out.issues.append(
            Issue(
                "I-401",
                "info",
                f"{sheet}: Invested was worked out as Qty × Avg Cost on {n:,} "  # noqa: RUF001
                f"row{'s' if n != 1 else ''}.",
                sheet=sheet,
            )
        )


def candidates_json(candidates: Sequence[Scored]) -> list[dict[str, Any]]:
    return [
        {
            "instrumentId": str(c.instrument.id),
            "name": c.instrument.name,
            "assetClass": c.instrument.asset_class,
            "isin": c.instrument.isin,
            "score": format(c.score, "f"),
        }
        for c in candidates
    ]
