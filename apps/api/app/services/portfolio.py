"""Valuation and consolidated holdings of a client on a date (PLAN.md §12, §17).

Computed on read from the current snapshots: an account's holdings on date D are the current
version of its latest snapshot with as_of_date ≤ D (§12.1), at market prices where there are any
(`services/prices.py`) and at the entered value otherwise.
A client's data is read in one pass; the arithmetic is in `app.analytics`.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, true
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import aggregate as agg
from app.analytics import valuation as val
from app.analytics.marking import Marked
from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holder import Holder
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.services import app_settings
from app.services.prices import merges, prices_for, survivor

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
    snaps = await latest_snapshots(db, [a.id for a, _ in live], day)
    return client, day, [AccountFacts(a, h, snaps.get(a.id)) for a, h in live]


async def latest_snapshots(
    db: AsyncSession, account_ids: list[uuid.UUID], day: date
) -> dict[uuid.UUID, Snapshot]:
    """The current version of each account's latest snapshot on or before the date."""
    return {
        s.account_id: s
        for s in (
            await db.execute(
                select(Snapshot)
                .where(
                    Snapshot.account_id.in_(account_ids),
                    Snapshot.status == "current",
                    Snapshot.is_deleted.is_(False),
                    Snapshot.as_of_date <= day,
                )
                .ext(distinct_on(Snapshot.account_id))
                .order_by(Snapshot.account_id, Snapshot.as_of_date.desc())
            )
        ).scalars()
    }


async def load(db: AsyncSession, client_id: uuid.UUID, as_of: date | None) -> Book:
    client, day, facts = await client_accounts(db, client_id, as_of)
    return Book(client, day, facts, await load_lines(db, facts, day))


async def load_lines(
    db: AsyncSession, facts: list[AccountFacts], day: date,
    instruments: Collection[uuid.UUID] | None = None,
) -> list[val.Line]:  # fmt: skip
    """The holding lines of the accounts, of any number of clients, valued on the day; of all
    instruments or only the ones given."""
    # Only the columns used: building whole records of both tables is slow for thousands.
    found = await db.execute(
        select(
            HoldingLine.snapshot_id, HoldingLine.currency, HoldingLine.quantity,
            HoldingLine.avg_cost, HoldingLine.invested_inr, HoldingLine.market_value_inr,
            HoldingLine.is_advised, Instrument.id, Instrument.name, Instrument.isin,
            Instrument.asset_class,
            func.coalesce(func.nullif(Instrument.crest_sector, ""), Instrument.sector),
            HoldingLine.source_sheet, HoldingLine.invested_native, HoldingLine.fx_rate,
            Instrument.fund_house,
        )
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(
            HoldingLine.snapshot_id.in_([f.snapshot.id for f in facts if f.snapshot]),
            HoldingLine.is_deleted.is_(False),
            true() if instruments is None else HoldingLine.instrument_id.in_(instruments),
        )
        .order_by(Instrument.name, HoldingLine.source_sheet, HoldingLine.source_row, HoldingLine.id)
    )  # fmt: skip
    by_snapshot: dict[uuid.UUID, list[tuple[Any, ...]]] = {}
    for snapshot_id, *rest in found.tuples():
        by_snapshot.setdefault(snapshot_id, []).append(tuple(rest))
    prices = await prices_for(
        db,
        (
            (row[6], f.snapshot.as_of_date)
            for f in facts
            if f.snapshot
            for row in by_snapshot.get(f.snapshot.id, [])
        ),
        day,
    )
    lines: list[val.Line] = []
    for f in facts:
        account, holder, snap = f.account, f.holder, f.snapshot
        for (
            currency, quantity, avg_cost, invested, value, line_advised,
            instrument_id, name, isin, asset_class, sector, sheet, invested_native, fx_rate,
            fund_house,
        ) in by_snapshot.get(snap.id, []) if snap else []:  # fmt: skip
            assert snap is not None  # noqa: S101 - no lines without one
            price = prices.mark((instrument_id, snap.as_of_date), sheet, currency, quantity, value)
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
                    value=price.value,
                    advised=bool(account.is_advised and line_advised),
                    price=price,
                    invested_native=invested_native,
                    fx_rate=fx_rate,
                    fund_house=fund_house,
                )
            )
    return lines


async def as_survivors(db: AsyncSession, lines: list[val.Line]) -> list[val.Line]:
    """The same lines with every merged instrument as the one it became: its id, name, class,
    sector and fund house. A line keeps the instrument it was entered with, so without this one
    holding would count as two, or under the old description."""
    merged = await merges(db)
    heirs = {survivor(x.instrument_id, merged) for x in lines if x.instrument_id in merged}
    if not heirs:
        return lines
    of = {
        i.id: i
        for i in (await db.execute(select(Instrument).where(Instrument.id.in_(heirs)))).scalars()
    }
    out = []
    for x in lines:
        i = of.get(survivor(x.instrument_id, merged)) if x.instrument_id in merged else None
        out.append(
            x
            if i is None
            else replace(
                x, instrument_id=i.id, instrument_name=i.name, isin=i.isin,
                asset_class=i.asset_class, sector=(i.crest_sector or None) or i.sector,
                fund_house=i.fund_house,
            )
        )  # fmt: skip
    return out


async def _gains(
    db: AsyncSession, facts: list[AccountFacts], day: date
) -> tuple[dict[tuple[uuid.UUID, str, bool], tuple[Decimal, Decimal]], list[Marked]]:
    """What market prices add to the entered values, per snapshot, asset class and advised flag:
    (to the value, to the gain), and how each line with a price was valued."""
    dates = {f.snapshot.id: f.snapshot.as_of_date for f in facts if f.snapshot}
    held = await db.execute(
        select(HoldingLine.instrument_id, HoldingLine.snapshot_id)
        .where(HoldingLine.snapshot_id.in_(list(dates)), HoldingLine.is_deleted.is_(False))
        .distinct()
    )
    prices = await prices_for(db, ((i, dates[s]) for i, s in held.tuples()), day)
    added: dict[tuple[uuid.UUID, str, bool], tuple[Decimal, Decimal]] = {}
    marks: list[Marked] = []
    if not prices.tracks:
        return added, marks
    lines = await db.execute(
        select(
            HoldingLine.snapshot_id, HoldingLine.instrument_id, Instrument.asset_class,
            HoldingLine.is_advised, HoldingLine.source_sheet, HoldingLine.currency,
            HoldingLine.quantity, HoldingLine.market_value_inr,
            HoldingLine.invested_inr.is_not(None),
        )
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(
            HoldingLine.snapshot_id.in_(list(dates)),
            HoldingLine.is_deleted.is_(False),
            HoldingLine.instrument_id.in_(prices.instruments),
        )
    )  # fmt: skip
    for (
        snap, instrument, kind, advised, sheet, currency, quantity, entered, costed,
    ) in lines.tuples():  # fmt: skip
        price = prices.mark((instrument, dates[snap]), sheet, currency, quantity, entered)
        marks.append(price)
        value, gain = added.get((snap, kind, advised), (Decimal(0), Decimal(0)))
        more = price.value - entered
        added[snap, kind, advised] = (value + more, gain + (more if costed else 0))
    return added, marks


async def group_totals(
    db: AsyncSession, facts: list[AccountFacts], day: date
) -> tuple[list[val.Group], val.Pricing]:
    """The holdings added up by the database: the overview needs totals, not lines. Only lines
    with a market price are read one by one."""
    added, marks = await _gains(db, facts, day)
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
        more, more_gain = added.get((snapshot_id, asset_class, line_advised), (0, 0))
        groups.append(
            val.Group(
                account_id=account.id,
                holder_id=by_snapshot[snapshot_id].holder.id,
                sleeve=account.sleeve,
                asset_class=asset_class,
                advised=bool(account.is_advised and line_advised),
                totals=val.Totals(worth + more, paid, gain + more_gain, lines, uncosted),
            )
        )
    # In the order of the accounts, so that equal rows are always listed the same way.
    order = {f.account.id: n for n, f in enumerate(facts)}
    groups.sort(key=lambda g: (order[g.account_id], g.asset_class))
    return groups, val.pricing(sum(g.totals.lines for g in groups), marks)


def _priced_view(p: val.Pricing) -> dict[str, Any]:
    return {
        "method": "marked" if p.priced else "entered",
        "pricing": {
            "lines": p.lines,
            "pricedLines": p.priced,
            "staleLines": p.stale,
            "linesToCheck": p.to_check,
            "latestPriceDate": p.latest.isoformat() if p.latest else None,
        },
    }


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
    groups, priced = await group_totals(db, facts, day)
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
        **_priced_view(priced),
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
    priced = val.pricing(len(pos.lines), (line.price for line in pos.lines))
    return {
        "priceDate": priced.latest.isoformat() if priced.latest else None,
        "priceStale": priced.stale > 0,
        "priceToCheck": priced.to_check > 0,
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
    advised, memo = val.split(await as_survivors(db, book.lines))
    positions = agg.consolidate(advised)
    return {
        "clientId": str(book.client.id),
        "asOfDate": book.as_of.isoformat(),
        **_priced_view(val.pricing(len(book.lines), (line.price for line in book.lines))),
        "dataQuality": "exact",
        "currency": "INR",
        "advisedTotal": _num(val.totals(advised).value),
        "positions": [_position_view(p, names) for p in positions],
        "overlaps": [_position_view(p, names) for p in agg.overlaps(positions)],
        "memo": [_position_view(p, names) for p in agg.consolidate(memo)],
        "concentration": concentration_view(agg.concentration(positions, await limits(db))),
    }


async def limits(db: AsyncSession) -> agg.Limits:
    return agg.Limits(
        await app_settings.decimal_number(db, "single_stock_limit_pct"),
        await app_settings.decimal_number(db, "sector_limit_pct"),
        await app_settings.decimal_number(db, "fund_house_limit_pct"),
    )


def limits_view(limit: agg.Limits) -> dict[str, Any]:
    """A limit of zero is no limit."""
    return {
        "stockPct": _num(limit.stock, 2) if limit.stock else None,
        "sectorPct": _num(limit.sector, 2) if limit.sector else None,
        "fundHousePct": _num(limit.fund_house, 2) if limit.fund_house else None,
    }


def breach_view(b: agg.Breach) -> dict[str, Any]:
    return {
        "kind": b.kind,
        "name": b.name,
        "weightPct": _num(b.share, 2),
        "limitPct": _num(b.limit, 2),
    }


def concentration_view(c: agg.Concentration) -> dict[str, Any]:
    top = c.held[: agg.TOP_N]
    stocks = [p for p in c.held if p.asset_class in agg.STOCK_CLASSES]
    houses = [h for h in c.houses if h[0] != agg.NO_HOUSE]

    def weight(value: Decimal) -> str | None:
        return _num(agg.share(value, c.gross), 2)

    return {
        "basis": "Advised holdings with a positive value, without cash and payables.",
        "grossValue": _num(c.gross),
        "top10Pct": weight(sum((p.value for p in top), Decimal(0))),
        "top10": [
            {
                "instrumentId": str(p.instrument_id),
                "name": p.name,
                "value": _num(p.value),
                "weightPct": weight(p.value),
            }
            for p in top
        ],
        "largestStock": (
            {"name": stocks[0].name, "weightPct": weight(stocks[0].value)} if stocks else None
        ),
        "sectors": [{"sector": s, "value": _num(v), "weightPct": weight(v)} for s, v in c.sectors],
        "fundHouses": [{"name": s, "value": _num(v), "weightPct": weight(v)} for s, v in c.houses],
        "singleAmcName": houses[0][0] if houses else None,
        "singleAmcPct": weight(houses[0][1]) if houses else None,
        "fundsWithoutHouse": c.funds_without_house,
        "breaches": [breach_view(b) for b in c.breaches],
    }
