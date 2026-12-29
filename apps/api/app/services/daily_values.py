"""Keeps ib_valuation_daily current (PLAN.md §12.3, M12): the value of every account on every day,
from its first holdings to today or its closing.

The worker works it out again per client (job `recompute_client`) after holdings, cash flows,
accounts or instruments change and after prices are loaded; and for everybody every night, early
on Sunday from the start. A run without a client in its payload queues one job per client.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from itertools import pairwise
from typing import Any

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.daily import Calendar, DailyLine, DayValue, Span, daily_values
from app.models.account import Account
from app.models.client import Client
from app.models.derived import DailyValue
from app.models.holder import Holder
from app.models.holdings import CashFlow, HoldingLine, Snapshot
from app.models.job import Job
from app.models.market import MarketHoliday
from app.services import app_settings, jobs
from app.services.portfolio import today_ist
from app.services.prices import NO_QUANTITY_SHEET, closes_for, merges, survivor

logger = logging.getLogger("intelbook.daily_values")

JOB = "recompute_client"
LOOK_BACK = timedelta(days=7)  # what a nightly run works out again
BATCH = 1000
ONE = timedelta(days=1)

Factory = async_sessionmaker[AsyncSession]


async def _queue(db: AsyncSession, clients: Iterable[uuid.UUID], since: date | None) -> int:
    """One job for each client; the caller commits it with the change itself. A job that still
    waits and starts as early is enough. It is locked until then, so that the worker cannot take
    it before the change can be read."""
    wanted = sorted({str(c) for c in clients})
    waiting = await db.execute(
        select(Job.payload)
        .where(
            Job.job_type == JOB,
            Job.status == "queued",
            Job.attempts == 0,  # one that failed before may be on its last attempt
            Job.payload["client_id"].astext.in_(wanted),
        )
        .with_for_update(skip_locked=True)
    )
    there = {
        p["client_id"]
        for p in waiting.scalars()
        if not p.get("since") or (since and p["since"] <= since.isoformat())
    }
    new = [c for c in wanted if c not in there]
    for client_id in new:
        payload = {"client_id": client_id, **({"since": since.isoformat()} if since else {})}
        await jobs.enqueue(db, JOB, payload, commit=False)
    return len(new)


async def queue_client(db: AsyncSession, client_id: uuid.UUID) -> None:
    """After a change to a client's holdings, flows or accounts; the caller commits both."""
    await _queue(db, [client_id], None)


async def queue_holders_of(db: AsyncSession, instruments: Iterable[uuid.UUID]) -> None:
    """After a merge or an edit of instruments; the caller commits. Lines keep the instrument
    they were entered with, so those of instruments merged into these count too."""
    wanted = set(instruments)
    if not wanted:
        return
    await db.flush()
    merged = await merges(db)
    ids = wanted | {key for key in merged if survivor(key, merged) in wanted}
    clients = await db.execute(
        select(Account.client_id)
        .join(Snapshot, Snapshot.account_id == Account.id)
        .join(HoldingLine, HoldingLine.snapshot_id == Snapshot.id)
        .where(HoldingLine.instrument_id.in_(ids), Snapshot.status == "current")
        .distinct()
    )
    await _queue(db, clients.scalars(), None)


async def queue_all(db: AsyncSession, since: date | None) -> int:
    """Every client with holdings, from `since` on; the caller commits, together with the prices
    that were loaded."""
    clients = await db.execute(
        select(Account.client_id)
        .join(Client, Client.id == Account.client_id)
        .join(Snapshot, Snapshot.account_id == Account.id)
        .where(Client.is_deleted.is_(False), Account.is_deleted.is_(False))
        .distinct()
    )
    return await _queue(db, clients.scalars(), since)


async def run_job(factory: Factory, payload: dict[str, Any]) -> None:
    if payload.get("client_id"):
        since = payload.get("since")
        await recompute(
            factory, uuid.UUID(payload["client_id"]), date.fromisoformat(since) if since else None
        )
        return
    # The run early on Sunday works out everything.
    night = date.fromisoformat(payload["night"]) if payload.get("night") else today_ist()
    async with factory() as db:
        await queue_all(db, None if night.weekday() == 6 else today_ist() - LOOK_BACK)
        await db.commit()


async def recompute(factory: Factory, client_id: uuid.UUID, since: date | None = None) -> None:
    """Bring the rows of a client's accounts up to date, from `since` on or from the start. Each
    account is a transaction of its own: nobody who edits an account waits for the others."""
    async with factory() as db:
        accounts = (
            await db.execute(
                select(Account.id).where(Account.client_id == client_id).order_by(Account.id)
            )
        ).scalars()
        ids = list(accounts)
    for account_id in ids:
        async with factory() as db:
            await _account(db, account_id, since)
            await db.commit()


async def _account(db: AsyncSession, account_id: uuid.UUID, since: date | None) -> None:
    # Two workers never write the same account together, and the second reads what is newest.
    key = func.hashtextextended(str(account_id), 0)
    await db.execute(select(func.pg_advisory_xact_lock(key)))
    closed_on, is_advised, gone = (
        await db.execute(
            select(
                Account.closed_on,
                Account.is_advised,
                or_(Account.is_deleted, Holder.is_deleted, Client.is_deleted),
            )
            .join(Holder, Holder.id == Account.holder_id)
            .join(Client, Client.id == Account.client_id)
            .where(Account.id == account_id)
        )
    ).one()
    today = today_ist()
    mine = DailyValue.account_id == account_id
    closed = closed_on if closed_on and closed_on <= today else None
    last = closed - ONE if closed else today  # a closed account has no holdings on its last day
    snapshots = await db.execute(
        select(Snapshot.id, Snapshot.as_of_date)
        .where(
            Snapshot.account_id == account_id,
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
            Snapshot.as_of_date <= last,
        )
        .order_by(Snapshot.as_of_date)
    )
    dated = [] if gone else list(snapshots.tuples())
    if not dated:
        await db.execute(delete(DailyValue).where(mine))
        return
    first = dated[0][1]
    await db.execute(
        delete(DailyValue).where(
            mine, or_(DailyValue.val_date < first, DailyValue.val_date > (closed or today))
        )
    )
    start = first
    if since:
        # Rows are there from the first day without a gap, or not at all.
        lowest, newest = (
            await db.execute(
                select(func.min(DailyValue.val_date), func.max(DailyValue.val_date)).where(mine)
            )
        ).one()
        if lowest == first:
            start = max(first, min(since, newest + ONE))
    flows = await _flows(db, account_id, start)
    holidays = (await db.execute(select(MarketHoliday.holiday_date))).scalars()
    limit = await app_settings.whole_number(db, "stale_price_days")
    calendar = Calendar(frozenset(holidays), limit)
    merged = await merges(db)
    ends = [b[1] - ONE for _, b in pairwise(dated)] + [last]
    # One snapshot at a time: years of prices for all of them would not fit in memory.
    for (snapshot, day), end in zip(dated, ends, strict=True):
        if end < start:
            continue
        lines = await _lines(db, snapshot, is_advised)
        held = {x.instrument for x in lines if x.priceable}
        closes = await closes_for(db, held, day, end, merged)
        found = daily_values([Span(day, end, lines)], closes, start, calendar)
        await _store(db, [_row(account_id, v, flows) for v in found])
    if closed and closed >= start:
        nothing = Decimal(0)
        end_value = DayValue(closed, nothing, nothing, nothing, nothing, nothing, nothing, 0)
        await _store(db, [_row(account_id, end_value, flows)])


async def _lines(db: AsyncSession, snapshot: uuid.UUID, account_advised: bool) -> list[DailyLine]:
    rows = await db.execute(
        select(
            HoldingLine.instrument_id, HoldingLine.currency, HoldingLine.quantity,
            HoldingLine.market_value_inr, HoldingLine.invested_inr, HoldingLine.is_advised,
            HoldingLine.source_sheet,
        ).where(HoldingLine.snapshot_id == snapshot, HoldingLine.is_deleted.is_(False))
    )  # fmt: skip
    return [
        DailyLine(
            instrument, currency, quantity, value, invested, account_advised and advised,
            currency == "INR" and sheet != NO_QUANTITY_SHEET,
        )
        for instrument, currency, quantity, value, invested, advised, sheet in rows.tuples()
    ]  # fmt: skip


def _row(account_id: uuid.UUID, v: DayValue, flows: dict[date, Decimal | None]) -> dict[str, Any]:
    return {
        "account_id": account_id, "val_date": v.day, "market_value_inr": v.value,
        "invested_inr": v.invested, "advised_value_inr": v.advised_value,
        "advised_invested_inr": v.advised_invested, "priced_value_inr": v.priced,
        "entered_value_inr": v.entered, "stale_price_count": v.stale,
        "net_flow_inr": flows.get(v.day, Decimal(0)),
    }  # fmt: skip


async def _flows(
    db: AsyncSession, account_id: uuid.UUID, start: date
) -> dict[date, Decimal | None]:
    """Money in less money out, per day. None: one of them has no amount in rupees."""
    found = await db.execute(
        select(CashFlow.flow_date, CashFlow.flow_type, CashFlow.amount_inr).where(
            CashFlow.account_id == account_id,
            CashFlow.is_external.is_(True),
            CashFlow.is_deleted.is_(False),
            CashFlow.flow_date >= start,
        )
    )
    out: dict[date, Decimal | None] = {}
    for day, kind, amount in found.tuples():
        so_far = out.get(day, Decimal(0))
        if amount is None or so_far is None:
            out[day] = None
        else:
            out[day] = so_far + (amount if kind == "deposit" else -amount)
    return out


async def _store(db: AsyncSession, rows: list[dict[str, Any]]) -> None:
    """Write what changed: a row that is the same already is left alone."""
    table = DailyValue.__table__
    keys = ("account_id", "val_date")
    for n in range(0, len(rows), BATCH):
        query = insert(DailyValue).values(rows[n : n + BATCH])
        changed = {c.name: query.excluded[c.name] for c in table.columns if c.name not in keys}
        await db.execute(
            query.on_conflict_do_update(
                index_elements=list(keys),
                set_=changed,
                where=or_(*(table.c[name].is_distinct_from(new) for name, new in changed.items())),
            )
        )
