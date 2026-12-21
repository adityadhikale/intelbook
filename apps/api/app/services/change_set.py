"""Loads what the change-set builder compares with, and stores the staged result
(PLAN.md §10.2 steps 12 and 13, §10.5).

`build_for_upload` reads the accounts of the client and, for each account and as-of date the file
mentions, the current snapshot to compare with, then builds the change set in a thread.
`store_change_set` writes the batches and changes and says which change each row-level issue is
about. Nothing reaches a business table: that is the commit (week 5).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.holder import Holder
from app.models.holdings import CashFlow, HoldingLine, PmsStatementSummary, Snapshot
from app.models.instrument import Instrument
from app.models.product import Product
from app.models.setting import Setting
from app.models.upload import Upload, UploadBatch, UploadChange
from app.services.instrument_matching import ended_in
from app.services.template_export import current_data
from app.template.changeset import (
    AccountInfo,
    ChangeSet,
    Prior,
    PriorLine,
    Tolerances,
    build_change_set,
    candidates_json,
)
from app.template.matcher import Outcome
from app.template.reader import Issue, ReadResult
from app.template.sheetdiff import RULES, stage_sheets

CHUNK = 5_000  # ids per query: far below the driver's limit on bound parameters
SETTING_KEYS = {
    "qty_price_pct": "qty_price_tolerance_pct",
    "pms_pct": "pms_tieout_tolerance_pct",
    "pms_abs_inr": "pms_tieout_tolerance_abs_inr",
    "value_move_pct": "value_move_warning_pct",
    "account_move_pct": "account_move_warning_pct",
}


async def tolerances(db: AsyncSession) -> Tolerances:
    """The thresholds from ib_settings; a missing or unusable one keeps its default."""
    rows = await db.execute(
        select(Setting.key, Setting.value).where(Setting.key.in_(SETTING_KEYS.values()))
    )
    found: dict[str, object] = {key: value for key, value in rows}
    chosen: dict[str, Decimal] = {}
    for name, key in SETTING_KEYS.items():
        try:
            value = Decimal(str(found[key]))
        except (KeyError, InvalidOperation):
            continue
        if value.is_finite() and value >= 0:
            chosen[name] = value
    return Tolerances(**chosen)


def _file_accounts(result: ReadResult) -> dict[str, tuple[str | None, bool | None]]:
    """Holder code and advised flag per account code, as the file's Accounts sheet says."""
    found: dict[str, tuple[str | None, bool | None]] = {}
    if result.spec is None:
        return found
    for sheet in result.spec.spec.sheets:
        if not (sheet.apply == "upsert_by_key" and sheet.key == ["account_code"]):
            continue
        for row in result.sheets.get(sheet.name, []):
            code = row.values.get("account_code")
            if not isinstance(code, str):
                continue
            holder = row.values.get("holder_code")
            advised = row.values.get("is_advised")
            found[code.strip().upper()] = (
                holder.strip().upper() if isinstance(holder, str) else None,
                advised if isinstance(advised, bool) else None,
            )
    return found


async def _accounts(
    db: AsyncSession, client_id: uuid.UUID, result: ReadResult
) -> dict[str, AccountInfo]:
    rows = await db.execute(
        select(Account.account_code, Account.id, Account.is_advised, Holder.holder_code)
        .join(Holder, Holder.id == Account.holder_id)
        .where(Account.client_id == client_id, Account.is_deleted.is_(False))
    )
    info = {
        code.upper(): AccountInfo(account_id, holder.upper(), advised)
        for code, account_id, advised, holder in rows
    }
    for code, (holder, advised) in _file_accounts(result).items():  # the file wins
        known = info.get(code, AccountInfo())
        info[code] = AccountInfo(
            known.account_id,
            holder if holder is not None else known.holder_code,
            advised if advised is not None else known.is_advised,
        )
    return info


def _dates(result: ReadResult) -> dict[str, set[date]]:
    """The as-of dates the file gives for each account code, on the holdings sheets."""
    found: dict[str, set[date]] = {}
    if result.spec is None:
        return found
    for sheet in result.spec.spec.sheets:
        if sheet.apply != "holdings_snapshot":
            continue
        for row in result.sheets.get(sheet.name, []):
            code, as_of = row.values.get("account_code"), row.values.get("as_of_date")
            if isinstance(code, str) and isinstance(as_of, date):
                found.setdefault(code.strip().upper(), set()).add(as_of)
    return found


def _prior_values(line: HoldingLine) -> dict[str, object]:
    return {
        "quantity": line.quantity,
        "avg_cost": line.avg_cost,
        "price": line.price_native,
        "invested": line.invested_native,
        "market_value": line.market_value_native,
        "fx_rate": line.fx_rate,
        "currency": line.currency,
        "is_advised": line.is_advised,
    }


async def _priors(
    db: AsyncSession, accounts: Mapping[str, AccountInfo], dates: Mapping[str, set[date]]
) -> dict[tuple[str, date], Prior | None]:
    """For each (account code, date): the current snapshot of that date, else the latest
    current snapshot before it (§10.5 step 1)."""
    ids = {code: accounts[code].account_id for code in dates if code in accounts}
    wanted_ids = [i for i in ids.values() if i is not None]
    snapshots: dict[uuid.UUID, list[Snapshot]] = {}
    for start in range(0, len(wanted_ids), CHUNK):
        found = await db.execute(
            select(Snapshot)
            .where(
                Snapshot.account_id.in_(wanted_ids[start : start + CHUNK]),
                Snapshot.status == "current",
                Snapshot.is_deleted.is_(False),
            )
            .order_by(Snapshot.account_id, Snapshot.as_of_date.desc())
        )
        for snap in found.scalars():
            snapshots.setdefault(snap.account_id, []).append(snap)
    chosen: dict[tuple[str, date], Snapshot] = {}
    for code, days in dates.items():
        for day in days:
            account_id = ids.get(code)
            pick = (
                next((s for s in snapshots.get(account_id, []) if s.as_of_date <= day), None)
                if account_id
                else None
            )
            if pick is not None:
                chosen[(code, day)] = pick
    lines: dict[uuid.UUID, list[PriorLine]] = {}
    snapshot_ids = sorted({s.id for s in chosen.values()})
    for start in range(0, len(snapshot_ids), CHUNK):
        line_rows = await db.execute(
            select(HoldingLine, Instrument)
            .join(Instrument, Instrument.id == HoldingLine.instrument_id)
            .where(
                HoldingLine.snapshot_id.in_(snapshot_ids[start : start + CHUNK]),
                HoldingLine.is_deleted.is_(False),
            )
        )
        pairs = [(row[0], row[1]) for row in line_rows]
        # A line may name an instrument that was merged since: it is compared as the instrument
        # the merge ended in, the same one the matcher finds for the file.
        ended = await ended_in(db, [instrument for _, instrument in pairs])
        for line, instrument in pairs:
            target = ended.get(instrument.id)
            if target is None:
                continue
            lines.setdefault(line.snapshot_id, []).append(
                PriorLine(
                    id=line.id,
                    instrument_id=target.id,
                    name=target.name,
                    sheet=line.source_sheet,
                    asset_class=target.asset_class,
                    values=_prior_values(line),
                    market_value_inr=line.market_value_inr,
                    invested_inr=line.invested_inr,
                )
            )
    priors: dict[tuple[str, date], Prior | None] = {
        (code, day): None for code, days in dates.items() for day in days
    }
    for key, snap in chosen.items():
        priors[key] = Prior(
            snapshot_id=snap.id,
            as_of_date=snap.as_of_date,
            invested_inr=snap.invested_inr,
            market_value_inr=snap.market_value_inr,
            lines={ln.instrument_id: ln for ln in lines.get(snap.id, [])},
        )
    return priors


async def build_for_upload(
    db: AsyncSession, result: ReadResult, client_id: uuid.UUID | None, outcome: Outcome
) -> ChangeSet:
    """The change set for the file, or an empty one when the client is not known. The client is
    passed by id: an earlier step may have ended the session's transaction, which expires every
    loaded object."""
    if client_id is None or result.spec is None:
        return ChangeSet()
    accounts = await _accounts(db, client_id, result)
    priors = await _priors(db, accounts, _dates(result))
    limits = await tolerances(db)
    held = await current_sheets(db, client_id, result)
    await db.rollback()  # reads are done: do not hold the connection while building
    change_set = await asyncio.to_thread(
        build_change_set, result, outcome.matches, accounts, priors, limits
    )
    change_set.others = await asyncio.to_thread(stage_sheets, result, held)
    change_set.issues.extend(_unsaved_sheets(result))
    return change_set


def _unsaved_sheets(result: ReadResult) -> list[Issue]:
    """I-402: a sheet with rows that the commit does not save (the advisory sheets, until
    their tables exist). The commit says so rather than let a person think they were kept."""
    if result.spec is None:
        return []
    staged = {rule.sheet for rule in RULES}
    out: list[Issue] = []
    for sheet in result.spec.spec.sheets:
        if not sheet.columns or sheet.apply == "holdings_snapshot" or sheet.name in staged:
            continue
        n = len(result.sheets.get(sheet.name, []))
        if n:
            out.append(
                Issue(
                    "I-402",
                    "info",
                    f"{sheet.name}: {n:,} row{'s' if n != 1 else ''} will not be saved. "
                    "This sheet is not saved yet.",
                    sheet=sheet.name,
                )
            )
    return out


async def current_sheets(
    db: AsyncSession, client_id: uuid.UUID, result: ReadResult
) -> dict[str, list[dict[str, Any]]]:
    """What IntelBook holds now for the sheets that are not holdings, in the template's shape.
    PMS summaries and cash flows are read only for the dates the file mentions."""
    data = await current_data(db, client_id)
    held: dict[str, list[dict[str, Any]]] = {k: list(v) for k, v in data.tables.items()}
    client = dict(data.client)
    code = result.sheets.get("Client", [None])[0]
    client["client_code"] = code.values.get("client_code") if code else None
    held["Client"] = [client]
    ids = {
        a.account_code: a.id
        for a in (await db.execute(select(Account).where(Account.client_id == client_id))).scalars()
    }
    codes = {v: k for k, v in ids.items()}
    names = {p.id: p.name for p in (await db.execute(select(Product))).scalars()}

    pms_dates = {r.values.get("as_of_date") for r in result.sheets.get("PMS Summary", [])}
    pms_dates.discard(None)
    if pms_dates and ids:
        rows = await db.execute(
            select(PmsStatementSummary).where(
                PmsStatementSummary.account_id.in_(list(ids.values())),
                PmsStatementSummary.as_of_date.in_(pms_dates),
                PmsStatementSummary.is_deleted.is_(False),
            )
        )
        held["PMS Summary"] = [
            {
                "account_code": codes[p.account_id],
                "as_of_date": p.as_of_date,
                "product": names.get(p.product_id) if p.product_id else None,
                "equity_cost": p.equity_cost,
                "equity_value": p.equity_value,
                "cash_balance": p.cash_balance,
                "payables": p.payables,
                "total_value": p.total_value,
                "realised_gain_reported": p.realised_gain_reported,
                "income_reported": p.income_reported,
                "return_reported": p.return_reported,
                "return_period_text": p.return_period_text,
                "source_text": p.source_text,
            }
            for p in rows.scalars()
        ]
    days = [
        d
        for d in (r.values.get("date") for r in result.sheets.get("Cash Flows", []))
        if isinstance(d, date)
    ]
    if days and ids:
        flows = await db.execute(
            select(CashFlow)
            .where(
                CashFlow.account_id.in_(list(ids.values())),
                CashFlow.flow_date >= min(days),
                CashFlow.flow_date <= max(days),
                CashFlow.is_deleted.is_(False),
            )
            .order_by(CashFlow.created_at, CashFlow.id)  # the order the commit pairs them in
        )
        held["Cash Flows"] = [
            {
                "account_code": codes[f.account_id],
                "date": f.flow_date,
                "flow_type": f.flow_type,
                "amount": f.amount,
                "currency": f.currency,
                "fx_rate": f.fx_rate,
                "notes": f.notes,
            }
            for f in flows.scalars()
        ]
    return held


@dataclass
class Stored:
    """Which change an issue is about: by (sheet, row), or for a removal by the issue itself."""

    by_row: dict[tuple[str, int], uuid.UUID] = field(default_factory=dict)
    by_issue: dict[int, uuid.UUID] = field(default_factory=dict)  # keyed by id(issue)


@dataclass(frozen=True)
class SavedDecision:
    """A decision carried into a new run: what was decided, by whom and when."""

    decision: dict[str, Any]
    decided_by: uuid.UUID | None
    decided_at: datetime | None


async def store_change_set(
    db: AsyncSession,
    upload: Upload,
    change_set: ChangeSet,
    decisions: Mapping[tuple[str, int], SavedDecision] | None = None,
    ticked: set[tuple[str, str]] | None = None,
) -> Stored:
    """Write the batches and changes of the upload's current run. Decisions saved against the
    same row in the run before are carried over, as applied."""
    batch_ids: dict[tuple[str, date], uuid.UUID] = {}
    for batch in change_set.batches:
        row = UploadBatch(
            id=uuid.uuid4(),
            upload_id=upload.id,
            run_no=upload.run_no,
            sheet_name="Holdings",
            account_id=batch.account_id,
            account_code=batch.account_code,
            as_of_date=batch.as_of_date,
            rows_parsed=batch.rows_parsed,
            rows_matched=batch.rows_matched,
            rows_failed=batch.rows_failed,
            invested_before=batch.invested_before,
            invested_after=batch.invested_after,
            value_before=batch.value_before,
            value_after=batch.value_after,
        )
        batch_ids[(batch.account_code, batch.as_of_date)] = row.id
        db.add(row)
    await db.flush()  # the changes point at their batches
    stored = Stored()
    ids: dict[int, uuid.UUID] = {}  # keyed by id(change)
    counts = {"added": 0, "updated": 0, "removed": 0}
    for change in change_set.changes:
        match = change.match
        picked = match is not None and match.status in ("matched", "suggested", "created")
        saved = (decisions or {}).get((change.sheet, change.row)) if change.row else None
        if saved is not None and (match is None or match.method not in ("manual", "created")):
            saved = None  # the choice could no longer be used: the line is asked about again
        row_id = uuid.uuid4()
        ids[id(change)] = row_id
        db.add(
            UploadChange(
                id=row_id,
                upload_id=upload.id,
                run_no=upload.run_no,
                batch_id=batch_ids.get((change.account_code, change.as_of_date)),
                sheet_name=change.sheet,
                row_number=change.row,
                entity_type="holding_line",
                natural_key=change.natural_key,
                target_id=change.target_id,
                change_type=change.change_type,
                old_values=change.old_values,
                new_values=change.new_values,
                changed_fields=change.changed_fields,
                matched_instrument_id=match.instrument.id
                if picked and match and match.instrument
                else None,
                decision={**saved.decision, "applied": True} if saved else None,
                decided_by=saved.decided_by if saved else None,
                decided_at=saved.decided_at if saved else None,
                match_method=match.method if picked and match else None,
                match_score=match.score if picked and match else None,
                candidates=candidates_json(match.candidates)
                if match and match.candidates
                else None,
            )
        )
        if change.row is not None:
            stored.by_row[(change.sheet, change.row)] = row_id
        if change.change_type in counts:
            counts[change.change_type] += 1
    missing = 0
    for other in change_set.others:
        flagged = other.change_type == "missing" and (other.sheet, other.natural_key) in (
            ticked or set()
        )
        db.add(
            UploadChange(
                id=(row_id := uuid.uuid4()),
                upload_id=upload.id,
                run_no=upload.run_no,
                sheet_name=other.sheet,
                row_number=other.row,
                entity_type=other.entity_type,
                natural_key=other.natural_key,
                change_type=other.change_type,
                old_values=other.old_values,
                new_values=other.new_values,
                changed_fields=other.changed_fields,
                apply_missing=flagged,
            )
        )
        if other.row is not None:
            stored.by_row[(other.sheet, other.row)] = row_id
        if other.change_type == "missing":
            missing += 1
        elif other.change_type in counts:
            counts[other.change_type] += 1
    upload.added_count = counts["added"]
    upload.updated_count = counts["updated"]
    upload.removed_count = counts["removed"]
    upload.missing_count = missing
    for issue, change in change_set.links:
        stored.by_issue[id(issue)] = ids[id(change)]
    await db.flush()
    return stored
