"""Valuation and consolidated holdings of a client on a date (PLAN.md §12, §17).

Computed on read from the current snapshots: an account's holdings on date D are the current
version of its latest snapshot with as_of_date ≤ D (§12.1). Phase 1 uses entered values only.
A client's data is read in one pass; the arithmetic is in `app.analytics`.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import aggregate as agg
from app.analytics import valuation as val
from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.services import app_settings

# India is UTC+05:30 all year (no daylight saving).
_IST_OFFSET = timedelta(hours=5, minutes=30)


def today_ist() -> date:
    return (datetime.now(UTC) + _IST_OFFSET).date()


def _num(value: Decimal | None, places: int = 4) -> str | None:
    """A decimal as plain text rounded to `places`, so no float ever carries money."""
    if value is None:
        return None
    text = format(value, f".{places}f")
    return text[1:] if text.startswith("-") and not text.strip("-0.") else text  # no "-0.0000"


@dataclass(frozen=True)
class AccountFacts:
    account: Account
    holder: Holder
    snapshot: Snapshot | None


@dataclass(frozen=True)
class Book:
    client: Client
    as_of: date
    accounts: list[AccountFacts]
    lines: list[val.Line]


async def _client(db: AsyncSession, client_id: uuid.UUID) -> Client:
    client = (
        await db.execute(select(Client).where(Client.id == client_id, Client.is_deleted.is_(False)))
    ).scalar_one_or_none()
    if client is None:
        raise AppError(404, "Client not found.")
    return client


async def client_accounts(
    db: AsyncSession, client_id: uuid.UUID, as_of: date | None
) -> tuple[Client, date, list[AccountFacts]]:
    """The client's accounts that are open on the date, each with its snapshot for it."""
    client = await _client(db, client_id)
    day = as_of or today_ist()
    rows = (
        await db.execute(
            select(Account, Holder)
            .join(
                Holder, (Holder.id == Account.holder_id) & (Holder.client_id == Account.client_id)
            )
            .where(
                Account.client_id == client_id,
                Account.is_deleted.is_(False),
                Holder.is_deleted.is_(False),
            )
            .order_by(Account.account_code)
        )
    ).all()
    live = [
        (account, holder)
        for account, holder in rows
        # A closed account has no holdings once its closing date has passed.
        if account.closed_on is None or account.closed_on > day
    ]
    # The current version of each account's latest snapshot on or before the date.
    snaps = {
        s.account_id: s
        for s in (
            await db.execute(
                select(Snapshot)
                .where(
                    Snapshot.account_id.in_([a.id for a, _ in live]),
                    Snapshot.status == "current",
                    Snapshot.is_deleted.is_(False),
                    Snapshot.as_of_date <= day,
                )
                .ext(distinct_on(Snapshot.account_id))
                .order_by(Snapshot.account_id, Snapshot.as_of_date.desc())
            )
        ).scalars()
    }
    return client, day, [AccountFacts(a, h, snaps.get(a.id)) for a, h in live]


async def load(db: AsyncSession, client_id: uuid.UUID, as_of: date | None) -> Book:
    client, day, facts = await client_accounts(db, client_id, as_of)
    # Only the columns used: building whole records of both tables is slow for thousands.
    found = await db.execute(
        select(
            HoldingLine.snapshot_id, HoldingLine.currency, HoldingLine.quantity,
            HoldingLine.avg_cost, HoldingLine.invested_inr, HoldingLine.market_value_inr,
            HoldingLine.is_advised, Instrument.id, Instrument.name, Instrument.isin,
            Instrument.asset_class,
            func.coalesce(func.nullif(Instrument.crest_sector, ""), Instrument.sector),
        )
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(
            HoldingLine.snapshot_id.in_([f.snapshot.id for f in facts if f.snapshot]),
            HoldingLine.is_deleted.is_(False),
        )
        .order_by(Instrument.name, HoldingLine.source_sheet, HoldingLine.source_row, HoldingLine.id)
    )  # fmt: skip
    by_snapshot: dict[uuid.UUID, list[tuple[Any, ...]]] = {}
    for snapshot_id, *rest in found.tuples():
        by_snapshot.setdefault(snapshot_id, []).append(tuple(rest))
    lines: list[val.Line] = []
    for f in facts:
        account, holder, snap = f.account, f.holder, f.snapshot
        for (
            currency, quantity, avg_cost, invested, value, line_advised,
            instrument_id, name, isin, asset_class, sector,
        ) in by_snapshot.get(snap.id, []) if snap else []:  # fmt: skip
            lines.append(
                val.Line(
                    account_id=account.id,
                    holder_id=holder.id,
                    sleeve=account.sleeve,
                    instrument_id=instrument_id,
                    instrument_name=name,
                    isin=isin,
                    asset_class=asset_class,
                    sector=sector,
                    currency=currency,
                    quantity=quantity,
                    avg_cost=avg_cost,
                    invested=invested,
                    value=value,
                    advised=bool(account.is_advised and line_advised),
                )
            )
    return Book(client, day, facts, lines)


async def _groups(db: AsyncSession, facts: list[AccountFacts]) -> list[val.Group]:
    """The holdings added up by the database: the overview needs totals, not lines."""
    by_snapshot = {f.snapshot.id: f for f in facts if f.snapshot}
    cost, value = HoldingLine.invested_inr, HoldingLine.market_value_inr
    found = await db.execute(
        select(
            HoldingLine.snapshot_id,
            Instrument.asset_class,
            HoldingLine.is_advised,
            func.sum(value),
            func.coalesce(func.sum(cost), 0),
            func.coalesce(func.sum(value - cost), 0),  # only the lines that carry a cost
            func.count(),
            func.count().filter(cost.is_(None)),
        )
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(HoldingLine.snapshot_id.in_(list(by_snapshot)), HoldingLine.is_deleted.is_(False))
        .group_by(HoldingLine.snapshot_id, Instrument.asset_class, HoldingLine.is_advised)
    )
    groups: list[val.Group] = []
    for (
        snapshot_id,
        asset_class,
        line_advised,
        worth,
        paid,
        gain,
        lines,
        uncosted,
    ) in found.tuples():
        account = by_snapshot[snapshot_id].account
        groups.append(
            val.Group(
                account_id=account.id,
                holder_id=by_snapshot[snapshot_id].holder.id,
                sleeve=account.sleeve,
                asset_class=asset_class,
                advised=bool(account.is_advised and line_advised),
                totals=val.Totals(worth, paid, gain, lines, uncosted),
            )
        )
    # In the order of the accounts, so that equal rows are always listed the same way.
    order = {f.account.id: n for n, f in enumerate(facts)}
    return sorted(groups, key=lambda g: (order[g.account_id], g.asset_class))


def totals_view(t: val.Totals) -> dict[str, Any]:
    return {
        "value": _num(t.value),
        "invested": _num(t.invested),
        "unrealisedPnl": _num(t.pnl),
        "returnOnCostPct": _num(t.return_on_cost, 2),
        "lines": t.lines,
        "linesWithoutCost": t.lines_without_cost,
    }


def _both(groups: list[val.Group]) -> dict[str, Any]:
    return {
        "advised": totals_view(val.combine(g.totals for g in groups if g.advised)),
        "memo": totals_view(val.combine(g.totals for g in groups if not g.advised)),
    }


def _breakdown(lines: list[val.Group], key: Any, label: Any) -> list[dict[str, Any]]:
    groups = val.group_by(lines, key)
    rows = [{"key": str(k) if k is not None else None, "label": label(k), **_both(v)}
            for k, v in groups.items()]  # fmt: skip
    rows.sort(key=lambda r: (-Decimal(r["advised"]["value"]), str(r["label"]).casefold()))
    return rows


async def valuation(db: AsyncSession, client_id: uuid.UUID, as_of: date | None) -> dict[str, Any]:
    client, day, facts = await client_accounts(db, client_id, as_of)
    groups = await _groups(db, facts)
    stale_days = await app_settings.whole_number(db, "stale_account_days")
    by_account = val.group_by(groups, lambda x: x.account_id)
    accounts = []
    for f in facts:
        own = by_account.get(f.account.id, [])
        snap = f.snapshot
        accounts.append(
            {
                "accountId": str(f.account.id),
                "accountCode": f.account.account_code,
                "label": f.account.label,
                "accountType": f.account.account_type,
                "holderId": str(f.holder.id),
                "holderName": f.holder.name,
                "sleeve": f.account.sleeve,
                "isAdvised": f.account.is_advised,
                "asOfDate": snap.as_of_date.isoformat() if snap else None,
                "versionNum": snap.version_num if snap else None,
                "ageDays": val.age_days(snap.as_of_date, day) if snap else None,
                "stale": val.is_stale(snap.as_of_date, day, stale_days) if snap else None,
                "hasData": snap is not None,
                **_both(own),
            }
        )
    holders = {f.holder.id: f.holder.name for f in facts}
    return {
        "clientId": str(client.id),
        "asOfDate": day.isoformat(),
        "method": "entered",
        "dataQuality": "exact",
        "currency": "INR",
        **_both(groups),
        "accounts": accounts,
        "byHolder": _breakdown(groups, lambda x: x.holder_id, lambda k: holders.get(k, "")),
        "bySleeve": _breakdown(groups, lambda x: x.sleeve, lambda k: k or "No sleeve"),
        "byAssetClass": _breakdown(groups, lambda x: x.asset_class, lambda k: k),
        "accountsWithoutData": [a["accountCode"] for a in accounts if not a["hasData"]],
    }


def _position_view(pos: agg.Position, names: dict[uuid.UUID, str]) -> dict[str, Any]:
    return {
        "instrumentId": str(pos.instrument_id),
        "name": pos.name,
        "isin": pos.isin,
        "assetClass": pos.asset_class,
        "sector": pos.sector,
        "quantity": _num(pos.quantity, 4),
        "value": _num(pos.value),
        "invested": _num(pos.invested),
        "unrealisedPnl": _num(pos.pnl),
        "returnOnCostPct": _num(pos.return_on_cost, 2),
        "linesWithoutCost": pos.lines_without_cost,
        "accountCount": pos.accounts,
        "costDiffersForHolder": len(agg.cost_differs(pos)) > 0,
        "accounts": [
            {
                "accountId": str(line.account_id),
                "accountCode": names.get(line.account_id, ""),
                "holderId": str(line.holder_id),
                "quantity": _num(line.quantity, 4),
                "avgCost": _num(line.avg_cost, 4),
                "value": _num(line.value),
                "invested": _num(line.invested),
            }
            for line in pos.lines
        ],
    }


async def consolidated(
    db: AsyncSession, client_id: uuid.UUID, as_of: date | None
) -> dict[str, Any]:
    book = await load(db, client_id, as_of)
    names = {f.account.id: f.account.account_code for f in book.accounts}
    advised, memo = val.split(book.lines)
    positions = agg.consolidate(advised)
    held = [p for p in positions if p.value > 0 and p.asset_class not in agg.BALANCE_CLASSES]
    gross = sum((p.value for p in held), Decimal(0))
    top = held[: agg.TOP_N]
    stocks = [p for p in held if p.asset_class in agg.STOCK_CLASSES]
    return {
        "clientId": str(book.client.id),
        "asOfDate": book.as_of.isoformat(),
        "method": "entered",
        "dataQuality": "exact",
        "currency": "INR",
        "advisedTotal": _num(val.totals(advised).value),
        "positions": [_position_view(p, names) for p in positions],
        "overlaps": [_position_view(p, names) for p in agg.overlaps(positions)],
        "memo": [_position_view(p, names) for p in agg.consolidate(memo)],
        "concentration": {
            "basis": "Advised holdings with a positive value, without cash and payables.",
            "grossValue": _num(gross),
            "top10Pct": _num(agg.share(sum((p.value for p in top), Decimal(0)), gross), 2),
            "top10": [
                {
                    "instrumentId": str(p.instrument_id),
                    "name": p.name,
                    "value": _num(p.value),
                    "weightPct": _num(agg.share(p.value, gross), 2),
                }
                for p in top
            ],
            "largestStock": (
                {"name": stocks[0].name, "weightPct": _num(agg.share(stocks[0].value, gross), 2)}
                if stocks
                else None
            ),
            "sectors": [
                {"sector": s, "value": _num(v), "weightPct": _num(agg.share(v, gross), 2)}
                for s, v in agg.sector_weights(positions)
            ],
            "singleAmcPct": None,  # no fund-house field on the instrument master yet
        },
    }
