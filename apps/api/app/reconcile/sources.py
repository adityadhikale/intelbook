"""What IntelBook holds for a client: from a filled template (nothing is saved, no database is
used) or from the database (read only). Both use the arithmetic of the commit (PLAN.md §26.6)."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.advisory import ReconciliationNote
from app.models.client import Client
from app.models.holdings import HoldingLine, PmsStatementSummary
from app.models.instrument import Instrument
from app.reconcile.compare import PMS_CLASSES, Account, Actual, Line
from app.services.accounts import check_dates
from app.services.change_set import tolerances
from app.services.portfolio import client_accounts, today_ist
from app.template.changeset import Tolerances
from app.template.holdingline import CommitError, identifier, line_fields
from app.template.reader import Issue, ReadResult, SpecLoader, read_workbook
from app.template.validate import KnownCodes, Limits, validate


class ReconcileError(ValueError):
    """The comparison cannot be made. The message is safe to show: it holds no client data."""


def _names(*values: Any) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(v).strip() for v in values if v and str(v).strip()))


def _code(value: Any) -> str:
    return str(value or "").strip().upper()


def from_file(data: bytes, load_spec: SpecLoader, as_of: date | None) -> tuple[Actual, list[Issue]]:
    """The figures of a filled template, and the errors that would stop its commit."""
    result = read_workbook(data, load_spec)
    day = as_of or today_ist()
    # The age of the holdings is a warning at most: it does not matter here.
    found = [*result.issues, *validate(result, KnownCodes(), today_ist(), Limits())]
    errors = [i for i in found if i.level == "error"]
    if not result.structure_ok or result.spec is None or not result.sheets:
        return Actual([], []), errors
    actual, refused = _file_actual(result, day)
    return actual, [*errors, *refused]


def _file_actual(result: ReadResult, day: date) -> tuple[Actual, list[Issue]]:
    sheets = result.spec.spec.sheets if result.spec else []
    rows: list[tuple[str, int, dict[str, Any], str, date]] = []
    latest: dict[str, date] = {}
    for sheet in sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        for row in result.sheets.get(sheet.name, []):
            code, held_on = _code(row.values.get("account_code")), row.values.get("as_of_date")
            if not code or not isinstance(held_on, date) or held_on > day:
                continue
            rows.append((sheet.name, row.number, row.values, code, held_on))
            latest[code] = max(held_on, latest.get(code, held_on))
    accounts: list[Account] = []
    for row in result.sheets.get("Accounts", []):
        v = row.values
        closed = v.get("closed_on")
        if not _code(v.get("account_code")) or (isinstance(closed, date) and closed <= day):
            continue
        code = _code(v.get("account_code"))
        accounts.append(
            Account(
                code=code,
                sleeve=v.get("sleeve"),
                is_advised=v.get("is_advised") is True,
                is_pms=v.get("account_type") == "pms",
                as_of=latest.get(code),
            )
        )
    known = {a.code: a for a in accounts}
    lines: list[Line] = []
    refused = _refused_by_the_commit(result)
    for sheet_name, number, values, code, held_on in rows:
        if code not in known or held_on != latest[code]:
            continue
        if values.get("quantity") == 0:
            continue  # sold: the commit stores no line, but the date is still the account's
        advised = known[code].is_advised
        try:
            f = line_fields(sheet_name, number, values, advised)
        except CommitError as exc:
            refused.append(Issue("E-000", "error", str(exc), sheet=sheet_name, row=number))
            continue
        lines.append(
            Line(
                account=code,
                sheet=sheet_name,
                names=_names(f["raw_name"], identifier(values), values.get("isin")),
                invested=f["invested_inr"],
                value=f["market_value_inr"],
                advised=advised and f["is_advised"],
            )
        )
    limits = Tolerances()
    return (
        Actual(
            accounts,
            lines,
            pms_totals={
                _code(r.values.get("account_code")): r.values["total_value"]
                for r in result.sheets.get("PMS Summary", [])
                if r.values.get("total_value") is not None
                and r.values.get("as_of_date") == latest.get(_code(r.values.get("account_code")))
            },
            noted=frozenset(
                _code(r.values.get("account_code"))
                for r in result.sheets.get("Notes & Reconciliation", [])
                if r.values.get("account_code")
            ),
            pms_pct=limits.pms_pct,
            pms_abs=limits.pms_abs_inr,
        ),
        refused,
    )


def _refused_by_the_commit(result: ReadResult) -> list[Issue]:
    """What the checks of an upload do not look at, and its commit then refuses."""
    out: list[Issue] = []
    for r in result.sheets.get("Accounts", []):
        v = r.values
        found = []
        if v.get("account_type") == "pms" and not v.get("product"):
            found.append("A PMS account needs its product.")
        opened, closed = v.get("opened_on"), v.get("closed_on")
        try:
            check_dates(
                str(v.get("status") or "active"),
                opened if isinstance(opened, date) else None,
                closed if isinstance(closed, date) else None,
            )
        except AppError as exc:
            if closed is not None or opened is not None:  # else it is E-215 already
                found.append(exc.message)
        out += [Issue("E-000", "error", m, sheet="Accounts", row=r.number) for m in found]
    seen: set[tuple[str, Any]] = set()
    for r in result.sheets.get("PMS Summary", []):
        key = (_code(r.values.get("account_code")), r.values.get("as_of_date"))
        if key in seen:
            message = "This account has another PMS Summary for the same date."
            out.append(Issue("E-000", "error", message, sheet="PMS Summary", row=r.number))
        seen.add(key)
    return out


async def from_database(db: AsyncSession, client_code: str, as_of: date | None) -> Actual:
    await db.execute(text("SET TRANSACTION READ ONLY"))
    client_id = (
        await db.execute(
            select(Client.id).where(
                Client.client_code == client_code.strip().upper(), Client.is_deleted.is_(False)
            )
        )
    ).scalar_one_or_none()
    if client_id is None:
        raise ReconcileError("No client has this Client ID in this database.")
    _, _, facts = await client_accounts(db, client_id, as_of)
    by_snapshot = {f.snapshot.id: f for f in facts if f.snapshot}
    found = await db.execute(
        select(HoldingLine, Instrument)
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(HoldingLine.snapshot_id.in_(list(by_snapshot)), HoldingLine.is_deleted.is_(False))
        .order_by(Instrument.name, HoldingLine.id)
    )
    lines = []
    for held, instrument in found:
        account = by_snapshot[held.snapshot_id].account
        lines.append(
            Line(
                account=account.account_code,
                sheet=held.source_sheet
                or (PMS_CLASSES.get(instrument.asset_class) if held.currency == "INR" else None),
                names=_names(instrument.name, held.raw_name, instrument.isin, held.raw_identifier),
                invested=held.invested_inr,
                value=held.market_value_inr,
                advised=bool(account.is_advised and held.is_advised),
            )
        )
    codes = {f.account.id: f.account.account_code for f in facts}
    dates = {f.account.id: f.snapshot.as_of_date for f in facts if f.snapshot}
    summaries = await db.execute(
        select(
            PmsStatementSummary.account_id,
            PmsStatementSummary.as_of_date,
            PmsStatementSummary.total_value,
        ).where(
            PmsStatementSummary.account_id.in_(list(codes)),
            PmsStatementSummary.is_deleted.is_(False),
        )
    )
    notes = await db.execute(
        select(ReconciliationNote.account_id).where(
            ReconciliationNote.client_id == client_id,
            ReconciliationNote.account_id.is_not(None),
            ReconciliationNote.is_deleted.is_(False),
        )
    )
    limits = await tolerances(db)
    return Actual(
        [
            Account(
                code=f.account.account_code,
                sleeve=f.account.sleeve,
                is_advised=f.account.is_advised,
                is_pms=f.account.account_type == "pms",
                as_of=f.snapshot.as_of_date if f.snapshot else None,
            )
            for f in facts
        ],
        lines,
        pms_totals={codes[a]: total for a, day, total in summaries if dates.get(a) == day},
        noted=frozenset(codes[a] for a in notes.scalars() if a in codes),
        pms_pct=limits.pms_pct,
        pms_abs=limits.pms_abs_inr,
    )
