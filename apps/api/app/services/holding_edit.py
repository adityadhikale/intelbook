"""Edit, add and remove one holding line in the portal (PLAN.md §10.5, Journey 6).

Nothing is changed in place. Each edit writes a new version of the account's snapshot for that
date: a copy of the current version with the one change, which becomes current while the old
version is marked superseded. The reason is required, the change is audited with the line
before and after, and the client's data version moves on so an open review is out of date.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.services.advisory_crud import _bump
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST
from app.services.daily_values import queue_client
from app.services.snapshots import _account, _lines, _money, snapshot_view
from app.template.holdingline import INR_SHEETS, LIMITS

CENT = Decimal("0.0001")
FX_STEP = Decimal("0.000001")
RUPEE_LIMIT = Decimal(10) ** 16  # the rupee columns hold 20 digits with 4 after the point
NOT_COPIED = ("id", "snapshot_id", "created_at", "created_by", "updated_at", "updated_by")
SHOWN = (
    "quantity", "avg_cost", "currency", "fx_rate", "invested_native", "market_value_native",
    "invested_inr", "market_value_inr", "unrealised_pnl_inr", "is_advised",
)  # fmt: skip


def _invalid(message: str, field: str | None = None) -> AppError:
    details = [{"code": "INVALID", "field": field}] if field else None
    return AppError(400, message, details)


def _in_rupees(line: dict[str, Any]) -> bool:
    return line.get("currency") == "INR" or line.get("source_sheet") in INR_SHEETS


def _worked(values: dict[str, Any], changes: dict[str, Any], *, new: bool) -> dict[str, Any]:
    """The columns of a line once `changes` are applied to `values`, with the rupee amounts and
    the profit worked out the way an upload does."""
    out = dict(values)
    for key in ("quantity", "avg_cost", "is_advised", "currency"):
        if key in changes:
            out[key] = changes[key]
    quantity, avg_cost = out["quantity"], out["avg_cost"]
    # Only what is being changed is checked, so an older line that would fail today's rules
    # can still have, say, its advised flag or its value corrected.
    if quantity is None or (quantity <= 0 and (new or "quantity" in changes)):
        raise _invalid("The quantity must be above zero.", "quantity")
    if avg_cost is not None and avg_cost < 0 and (new or "avg_cost" in changes):
        raise _invalid("The average cost cannot be negative.", "avgCost")
    if _in_rupees(out):
        if "fx_rate" in changes and changes["fx_rate"] != Decimal(1):
            raise _invalid("This line is in rupees, so the FX rate is 1.", "fxRate")
        fx = Decimal(1)
    else:
        given: Decimal | None = changes.get("fx_rate", out["fx_rate"] if not new else None)
        if given is None:
            raise _invalid(f"A {out['currency']} amount needs an FX rate.", "fxRate")
        fx = given.quantize(FX_STEP, ROUND_HALF_UP)  # as the database stores it
        if fx <= 0:
            raise _invalid("The FX rate must be above zero (6 decimal places are kept).", "fxRate")
    if "invested" in changes:
        invested = changes["invested"]
    elif new:
        invested = quantity * avg_cost if avg_cost is not None else None
    elif ("quantity" in changes or "avg_cost" in changes) and avg_cost is not None:
        invested = quantity * avg_cost
    else:
        invested = out.get("invested_native")
    market = changes.get("market_value", out.get("market_value_native"))
    if market is None:
        raise _invalid("Give the market value.", "marketValue")
    for name, value, key in (
        ("quantity", quantity, "quantity"), ("average cost", avg_cost, "avg_cost"),
        ("invested amount", invested, "invested"), ("market value", market, "market"),
        ("FX rate", fx, "fx"),
    ):  # fmt: skip
        if value is not None and abs(value) >= LIMITS[key]:
            raise _invalid(f"The {name} is too large.")
    same_rate = not new and fx == out.get("fx_rate")
    # An amount that was not touched keeps its stored rupee value rather than being worked out
    # again from rounded native figures.
    if not new and invested == out.get("invested_native") and same_rate:
        invested_inr = out.get("invested_inr")
    else:
        invested_inr = (
            (invested * fx).quantize(CENT, ROUND_HALF_UP) if invested is not None else None
        )
    if not new and market == out.get("market_value_native") and same_rate:
        market_inr = out["market_value_inr"]
    else:
        market_inr = (market * fx).quantize(CENT, ROUND_HALF_UP)
    for name, rupees in (("invested amount", invested_inr), ("market value", market_inr)):
        if rupees is not None and abs(rupees) >= RUPEE_LIMIT:
            raise _invalid(f"The {name} in rupees is too large.")
    out.update(
        fx_rate=fx, invested_native=invested, market_value_native=market,
        invested_inr=invested_inr, market_value_inr=market_inr,
        unrealised_pnl_inr=market_inr - invested_inr if invested_inr is not None else None,
    )  # fmt: skip
    return out


def _columns(line: HoldingLine) -> dict[str, Any]:
    return {c.key: getattr(line, c.key) for c in HoldingLine.__table__.columns}


def _shown(values: dict[str, Any] | None) -> dict[str, Any] | None:
    if values is None:
        return None
    out: dict[str, Any] = {}
    for key in SHOWN:
        value = values.get(key)
        out[key] = value if isinstance(value, (bool, str)) or value is None else _money(value)
    return out


async def _lock(db: AsyncSession, client_id: uuid.UUID) -> Client:
    client = (
        await db.execute(
            select(Client)
            .where(Client.id == client_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if client.is_deleted:
        raise AppError(404, "Account not found.")
    return client


async def _current(db: AsyncSession, account_id: uuid.UUID, as_of: Any) -> Snapshot | None:
    return (
        await db.execute(
            select(Snapshot)
            .where(
                Snapshot.account_id == account_id,
                Snapshot.as_of_date == as_of,
                Snapshot.status == "current",
                Snapshot.is_deleted.is_(False),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _write(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, client: Client, account: Account,
    old: Snapshot | None, as_of: Any, reason: str, kept: list[dict[str, Any]],
    action: str, before: dict[str, Any] | None, after: dict[str, Any] | None,
    instrument: Instrument,
) -> tuple[Snapshot, uuid.UUID | None]:  # fmt: skip
    """The new version: `kept` are the lines it holds (plain column dicts; the one that was
    just added or changed carries the key `_target`)."""
    now = datetime.now(UTC)
    highest = (
        await db.execute(
            select(func.max(Snapshot.version_num)).where(
                Snapshot.account_id == account.id, Snapshot.as_of_date == as_of
            )
        )
    ).scalar_one()
    if old is not None:
        old.status = "superseded"
        await db.flush()  # one current snapshot per account and date
    snap = Snapshot(
        id=uuid.uuid4(), account_id=account.id, as_of_date=as_of, version_num=(highest or 0) + 1,
        status="current", source="portal", upload_id=None,
        supersedes_id=old.id if old is not None else None, edit_reason=reason,
        committed_by=auth.user.id, committed_at=now, created_by=auth.user.id,
    )  # fmt: skip
    db.add(snap)
    await db.flush()
    invested: Decimal | None = None
    value = Decimal(0)
    target_id: uuid.UUID | None = None
    for values in kept:
        values = dict(values)
        is_target = values.pop("_target", False)
        line = HoldingLine(id=uuid.uuid4(), snapshot_id=snap.id, created_by=auth.user.id, **values)
        if is_target:
            target_id = line.id
        db.add(line)
        value += values["market_value_inr"]
        if values["invested_inr"] is not None:
            invested = (invested or Decimal(0)) + values["invested_inr"]
    if abs(value) >= RUPEE_LIMIT or (invested is not None and abs(invested) >= RUPEE_LIMIT):
        raise _invalid("The total of the holdings in rupees is too large.")
    snap.invested_inr, snap.market_value_inr, snap.line_count = invested, value, len(kept)
    await db.flush()
    await db.refresh(snap)  # the totals as the database stores them
    await _bump(db, client)
    await write_audit(
        db,
        AuditEvent(
            event_type="SNAPSHOT_EDIT", entity_type="snapshot", entity_id=snap.id,
            client_id=client.id, user_id=auth.user.id, session_id=auth.session.id,
            before_state={
                "action": action, "version": old.version_num if old is not None else None,
                "account": account.account_code, "instrument": instrument.name,
                "line": _shown(before),
            },
            after_state={
                "version": snap.version_num, "as_of_date": as_of.isoformat(),
                "lines": len(kept), "market_value_inr": _money(snap.market_value_inr),
                "line": _shown(after),
            },
            reason=reason, ip_address=ctx.ip_address, user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )  # fmt: skip
    await queue_client(db, client.id)
    await db.commit()
    return snap, target_id


async def _kept(db: AsyncSession, snapshot_id: uuid.UUID) -> list[dict[str, Any]]:
    out = []
    for line, _ in await _lines(db, snapshot_id):
        values = _columns(line)
        for key in NOT_COPIED:
            values.pop(key)
        values["_source_id"] = line.id
        out.append(values)
    return out


def _result(snap: Snapshot, who: str, line_id: uuid.UUID | None) -> dict[str, Any]:
    return {**snapshot_view(snap, who), "lineId": str(line_id) if line_id else None}


async def _open_line(
    db: AsyncSession, auth: AuthContext, line_id: uuid.UUID
) -> tuple[Client, Account, Snapshot, HoldingLine, Instrument]:
    found = (
        await db.execute(
            select(HoldingLine, Snapshot)
            .join(Snapshot, Snapshot.id == HoldingLine.snapshot_id)
            .where(
                HoldingLine.id == line_id,
                HoldingLine.is_deleted.is_(False),
                Snapshot.is_deleted.is_(False),
            )
        )
    ).one_or_none()
    if found is None:
        raise AppError(404, "Holding line not found.")
    account = await _account(db, found[1].account_id)
    client = await _lock(db, account.client_id)
    account = await _account(db, account.id)
    snap = await _current(db, account.id, found[1].as_of_date)
    if snap is None or snap.id != found[1].id:
        raise AppError(
            409, "This version of the holdings was replaced. Reload the page and try again."
        )
    line = (
        await db.execute(
            select(HoldingLine)
            .where(HoldingLine.id == line_id, HoldingLine.is_deleted.is_(False))
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if line is None:
        raise AppError(404, "Holding line not found.")
    instrument = await db.get(Instrument, line.instrument_id)
    if instrument is None:
        raise AppError(404, "Holding line not found.")
    return client, account, snap, line, instrument


async def edit_line(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, line_id: uuid.UUID,
    changes: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    client, account, snap, line, instrument = await _open_line(db, auth, line_id)
    before = _columns(line)
    column = {"invested": "invested_native", "market_value": "market_value_native"}
    changes = {k: v for k, v in changes.items() if before[column.get(k, k)] != v}  # real changes
    after = _worked(before, changes, new=False)
    if all(before[k] == after[k] for k in SHOWN):
        return _result(snap, auth.user.full_name, line.id)  # nothing changed: no new version
    kept = []
    for values in await _kept(db, snap.id):
        if values.pop("_source_id") == line.id:
            values.update({k: after[k] for k in SHOWN} | {"_target": True})
        kept.append(values)
    new, target = await _write(
        db, ctx, auth, client, account, snap, snap.as_of_date, reason, kept, "edit",
        before, after, instrument,
    )  # fmt: skip
    return _result(new, auth.user.full_name, target)


async def remove_line(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, line_id: uuid.UUID, reason: str
) -> dict[str, Any]:
    client, account, snap, line, instrument = await _open_line(db, auth, line_id)
    kept = []
    for values in await _kept(db, snap.id):
        if values.pop("_source_id") != line.id:
            kept.append(values)
    new, _ = await _write(
        db, ctx, auth, client, account, snap, snap.as_of_date, reason, kept, "remove",
        _columns(line), None, instrument,
    )  # fmt: skip
    return _result(new, auth.user.full_name, None)


async def add_line(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, account_id: uuid.UUID,
    values: dict[str, Any], reason: str,
) -> dict[str, Any]:  # fmt: skip
    account = await _account(db, account_id)
    client = await _lock(db, account.client_id)
    account = await _account(db, account_id)
    if account.status == "closed":
        raise AppError(409, "This account is closed. Holdings cannot be added to it.")
    instrument = await db.get(Instrument, values["instrument_id"])
    if instrument is None or instrument.is_deleted:
        raise _invalid("That instrument does not exist.", "instrumentId")
    if instrument.merged_into_id is not None:
        raise _invalid("That instrument was merged into another. Choose the surviving one.",
                       "instrumentId")  # fmt: skip
    as_of = values.get("as_of_date")
    if as_of is None:
        as_of = (
            await db.execute(
                select(func.max(Snapshot.as_of_date)).where(
                    Snapshot.account_id == account.id,
                    Snapshot.status == "current",
                    Snapshot.is_deleted.is_(False),
                )
            )
        ).scalar_one()
        if as_of is None:
            raise _invalid("This account has no holdings yet. Give the as-of date.", "asOfDate")
    elif as_of > datetime.now(IST).date():
        raise _invalid("The as-of date cannot be in the future.", "asOfDate")
    old = await _current(db, account.id, as_of)
    kept = await _kept(db, old.id) if old is not None else []
    if any(k["instrument_id"] == instrument.id for k in kept):
        raise AppError(
            409, "This instrument is already on the account for that date. Edit its line instead."
        )
    advised = account.is_advised if values.get("is_advised") is None else values["is_advised"]
    base = {
        "instrument_id": instrument.id, "raw_name": instrument.name,
        "raw_identifier": instrument.isin or instrument.ticker, "source_sheet": None,
        "source_row": None, "match_method": "manual", "match_score": None,
        "quantity": values["quantity"], "avg_cost": values.get("avg_cost"),
        "currency": values.get("currency") or "INR", "fx_rate": None,
        "is_advised": advised,
    }  # fmt: skip
    changes = {"market_value": values["market_value"]}
    if values.get("invested") is not None:
        changes["invested"] = values["invested"]
    if values.get("fx_rate") is not None:
        changes["fx_rate"] = values["fx_rate"]
    worked = _worked(
        {**base, "invested_native": None, "market_value_native": None, "price_native": None,
         "realised_pnl_reported": None, "xirr_reported": None, "source_text": None,
         "notes": None, "extra": None, "invested_inr": None, "market_value_inr": None,
         "unrealised_pnl_inr": None},
        changes, new=True,
    )  # fmt: skip
    for existing in kept:
        existing.pop("_source_id")
    worked["_target"] = True
    kept.append(worked)
    snap, target = await _write(
        db, ctx, auth, client, account, old, as_of, reason, kept, "add", None, worked, instrument
    )
    return _result(snap, auth.user.full_name, target)
