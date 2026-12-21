"""Staging the sheets that are not holdings (PLAN.md §10.3, §10.7, §11.5): Client, Holders,
Accounts, Products & Fees, PMS Summary and Cash Flows. Each row is compared with what IntelBook
holds now, by the sheet's key: added, updated, unchanged, and (for the three sheets where a row
can stop being listed) missing. A blank cell does not change anything. A PAN is never kept: only
its last four digits are staged and compared. Pure: no database, no clock."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.template.reader import ReadResult, Row

PAN_MASK = "XXXXXX"
LABEL = "_record"  # how a person names the record; staged with the values, not a column
# Columns the commit does not store as a change of their own, so they never show as updated:
# the default benchmark (no field yet) and a note on an investment (it rides on a fee row).
NOT_COMPARED = {("Client", "default_benchmark"), ("Products & Fees", "notes")}
# Digits the database keeps; a file value with more is compared at the stored scale.
SCALE = {"fx_rate": 6, "return_reported": 6}
DEFAULT_SCALE = 4


@dataclass(frozen=True)
class SheetRule:
    sheet: str
    entity: str
    key: tuple[str, ...]
    can_go_missing: bool = False


RULES: tuple[SheetRule, ...] = (
    SheetRule("Client", "client", ("client_code",)),
    SheetRule("Holders", "holder", ("holder_code",), True),
    SheetRule("Accounts", "account", ("account_code",), True),
    SheetRule(
        "Products & Fees", "client_investment", ("account_code", "product", "start_date"), True
    ),
    SheetRule("PMS Summary", "pms_summary", ("account_code", "as_of_date")),
    SheetRule(
        "Cash Flows", "cash_flow", ("account_code", "date", "flow_type", "amount", "currency")
    ),
)  # fmt: skip


@dataclass
class StagedRow:
    sheet: str
    row: int | None
    entity_type: str
    natural_key: str
    change_type: str  # added, updated, unchanged, missing
    old_values: dict[str, Any] | None = None
    new_values: dict[str, Any] | None = None
    changed_fields: list[str] = field(default_factory=list)


def _fit(key: str, value: Decimal) -> Decimal:
    try:
        return value.quantize(Decimal(1).scaleb(-SCALE.get(key, DEFAULT_SCALE)))
    except InvalidOperation:  # too many digits for the column: compared as it is
        return value


def _norm(value: Any, key: str = "", *, fold: bool = False) -> Any:
    """A value in the form two values are compared in. Text keeps its case unless `fold`."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, Decimal):
        value = _fit(key, value)
        return value.normalize() if value != 0 else Decimal(0)
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = " ".join(str(value).split())
    return (text.casefold() if fold else text) or None


def _json(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _mask(pan: Any) -> str | None:
    text = str(pan).strip() if pan is not None else ""
    return f"{PAN_MASK}{text[-4:]}" if len(text) >= 4 else None


def _clean(values: Mapping[str, Any]) -> dict[str, Any]:
    out = dict(values)
    if "pan" in out:
        out["pan"] = _mask(out["pan"]) if out["pan"] is not None else None
    return out


def natural_key(rule: SheetRule, values: Mapping[str, Any]) -> str:
    """How a record is matched: case and spacing do not matter."""
    return "|".join(str(_json(_norm(values.get(k), k, fold=True))) for k in rule.key)


def _record(rule: SheetRule, values: Mapping[str, Any]) -> str:
    """How a person names the record: the key as written, not as matched."""
    return " · ".join(str(_json(values.get(k))) for k in rule.key)


def _occurrence(seen: Mapping[str, Any], key: str) -> str:
    """The key of the nth time a record appears: the first keeps its key, later ones get #n,
    so two equal flows on one day are two records, not one."""
    count = sum(1 for k in seen if k == key or k.startswith(f"{key}#"))
    return key if count == 0 else f"{key}#{count + 1}"


def _same(key: str, new: Any, old: Any) -> bool:
    if key == "high_water_mark" and old is None:
        old = False  # no fee row yet: no high-water mark
    return bool(_norm(new, key) == _norm(old, key))


def _stage_row(rule: SheetRule, row: Row, now: Mapping[str, Any] | None, key: str) -> StagedRow:
    new = _clean(row.values)
    label = {LABEL: _record(rule, row.values)}
    shown_new = {k: _json(v) for k, v in new.items() if v is not None} | label
    if now is None:
        return StagedRow(rule.sheet, row.number, rule.entity, key, "added", None, shown_new)
    old = _clean(now)
    changed = [
        k
        for k, v in new.items()
        if k not in rule.key
        and v is not None
        and (rule.sheet, k) not in NOT_COMPARED
        and not _same(k, v, old.get(k))
    ]
    if not changed:  # as IntelBook has it: nothing to show
        return StagedRow(rule.sheet, row.number, rule.entity, key, "unchanged", None, label)
    shown_old = {k: _json(old.get(k)) for k in shown_new if old.get(k) is not None} | label
    return StagedRow(
        rule.sheet, row.number, rule.entity, key, "updated", shown_old, shown_new, changed
    )


def _eligible(rule: SheetRule, current: Mapping[str, Any]) -> bool:
    """A row that can show as missing: not already closed or ended."""
    if rule.sheet == "Accounts":
        return current.get("status") != "closed"
    if rule.sheet == "Products & Fees":
        return current.get("end_date") is None
    return True


def stage_sheets(
    result: ReadResult,
    current: Mapping[str, Sequence[Mapping[str, Any]]],
    unreadable: set[str] | None = None,
) -> list[StagedRow]:
    """`current`: what IntelBook holds, by sheet, each row column key -> value in the shape the
    template uses. `unreadable`: sheets where nothing is called missing. A sheet with a row
    that failed a check is also never asked about: the row's key cannot be trusted, so the
    record it was meant for would look missing. Such rows are left out of the staging (their
    problem is already an issue)."""
    bad_rows = {(s, r) for s, r, _ in result.failed_cells}
    bad_rows |= {
        (i.sheet, i.row) for i in result.issues if i.level == "error" and i.sheet and i.row
    }
    staged: list[StagedRow] = []
    for rule in RULES:
        rows = result.sheets.get(rule.sheet)
        if rows is None:
            continue
        held: dict[str, Mapping[str, Any]] = {}
        for r in current.get(rule.sheet, ()):
            held[_occurrence(held, natural_key(rule, r))] = r
        seen: dict[str, bool] = {}
        counted: dict[str, bool] = {}
        has_bad_row = False
        for row in rows:
            if (rule.sheet, row.number) in bad_rows:
                has_bad_row = True
                continue
            key = _occurrence(counted, natural_key(rule, row.values))
            counted[key] = seen[key] = True
            staged.append(_stage_row(rule, row, held.get(key), key))
        askable = rule.can_go_missing and rows and not has_bad_row
        if askable and rule.sheet not in (unreadable or set()):
            for key, now in held.items():
                if key not in seen and _eligible(rule, now):
                    shown = {k: _json(v) for k, v in _clean(now).items() if v is not None}
                    shown[LABEL] = _record(rule, now)
                    staged.append(StagedRow(rule.sheet, None, rule.entity, key, "missing", shown))
    return staged
