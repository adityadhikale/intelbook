"""Returns of a client's holdings and asset classes (PLAN.md §12.2), worked out when asked for.

A holding is one instrument across the advised accounts. Its value on a day is made from the
holdings in force and that day's price, as the daily values are. Money put in or taken out is
estimated from the change in invested money, so dividends and interest are not part of these
returns. A holding in another currency also gets its return in that currency, from the values
and cost as uploaded. CREST's fee is charged on accounts, so there is no return after fees
here. Cash and payables are left out.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.combined import Member, Point, add_cost, restated
from app.analytics.daily import Calendar, DailyLine, marks
from app.analytics.periods import Period
from app.models.holdings import HoldingLine, Snapshot
from app.models.instrument import Instrument
from app.models.market import MarketHoliday
from app.services import app_settings
from app.services import performance as perf
from app.services.portfolio import today_ist
from app.services.prices import NO_QUANTITY_SHEET, closes_for, merges, survivor

LEFT_OUT = ("cash", "payable")
ONE = timedelta(days=1)
ZERO = Decimal(0)

Points = dict[tuple[uuid.UUID, uuid.UUID], dict[date, Point]]  # (account, instrument)
# What a snapshot holds of an instrument in its own currency: (value, invested).
Native = tuple[Decimal, Decimal | None]


@dataclass(frozen=True)
class Row:
    key: str
    label: str
    members: list[Member]  # in rupees
    currency: str | None  # of a holding in another currency
    native: list[Member]  # the same holding in that currency


async def _account_points(
    db: AsyncSession, d: perf.AccountData, days: Sequence[date], as_of: date, today: date,
    calendar: Calendar, merged: dict[uuid.UUID, uuid.UUID], into: Points,
    foreign: Points, currencies: dict[uuid.UUID, str],
) -> None:  # fmt: skip
    """The value of each instrument of an advised account on the days asked for (in order). A
    holding that has gone gets one value of nothing on the first day without it."""
    closed = d.closed(today)
    last = min(as_of, closed - ONE) if closed else as_of
    rows = await db.execute(
        select(Snapshot.id, Snapshot.as_of_date)
        .where(
            Snapshot.account_id == d.account.id,
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
            Snapshot.as_of_date <= last,
        )
        .order_by(Snapshot.as_of_date)
    )
    dated = [(key, day) for key, day in rows]
    if not dated:
        return
    # All of the account's lines and prices at once: a query for each snapshot is too slow.
    stored = await db.execute(
        select(
            HoldingLine.snapshot_id, HoldingLine.instrument_id, HoldingLine.currency,
            HoldingLine.quantity, HoldingLine.market_value_inr, HoldingLine.invested_inr,
            HoldingLine.source_sheet, HoldingLine.market_value_native,
            HoldingLine.invested_native, HoldingLine.fx_rate,
        ).where(
            HoldingLine.snapshot_id.in_([key for key, _ in dated]),
            HoldingLine.is_deleted.is_(False),
            HoldingLine.is_advised.is_(True),
        )
    )  # fmt: skip
    lines_of: dict[uuid.UUID, list[DailyLine]] = defaultdict(list)
    native_of: dict[uuid.UUID, dict[uuid.UUID, Native]] = defaultdict(dict)
    rates: dict[uuid.UUID, dict[uuid.UUID, tuple[Decimal, Decimal]]] = defaultdict(dict)
    for (
        snapshot, instrument, currency, quantity, value, invested, sheet, own_value, own_cost, rate
    ) in stored:  # fmt: skip
        if currency != "INR":
            key = survivor(instrument, merged)
            if own_cost is not None:
                add_cost(rates[snapshot], key, own_cost, rate)
            currencies[key] = currency
            total, cost = native_of[snapshot].get(key, (ZERO, ZERO))
            native_of[snapshot][key] = (
                total + own_value,
                None if cost is None or own_cost is None else cost + own_cost,
            )
        lines_of[snapshot].append(
            DailyLine(
                instrument, currency, quantity, value, invested, True,
                currency == "INR" and sheet != NO_QUANTITY_SHEET,
            )
        )  # fmt: skip
    priced = {x.instrument for found in lines_of.values() for x in found if x.priceable}
    closes = await closes_for(db, priced, dated[0][1], last, merged)
    held_before: set[uuid.UUID] = set()
    # What the exchange rate alone has added to each instrument's rupee cost so far.
    exchange: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    previous: dict[uuid.UUID, tuple[Decimal, Decimal]] = {}
    for n, (snapshot, since) in enumerate(dated):
        until = dated[n + 1][1] - ONE if n + 1 < len(dated) else last
        found = lines_of[snapshot]
        for instrument, now in rates[snapshot].items():
            exchange[instrument] += restated(previous, {instrument: now})
        previous = rates[snapshot]
        wanted = days[bisect_right(days, since - ONE) : bisect_right(days, until)]
        values: dict[uuid.UUID, dict[date, tuple[Decimal, Decimal | None, bool]]] = defaultdict(
            dict
        )
        held: set[uuid.UUID] = set()
        for line in found:
            instrument = survivor(line.instrument, merged)
            held.add(instrument)
            steps = marks(line, since, until, closes.get(line.instrument, ()), calendar)
            starts = [day for day, _ in steps]
            for day in wanted:
                mark = steps[bisect_right(starts, day) - 1][1]
                value, invested, carried = values[instrument].get(day, (ZERO, ZERO, False))
                unknown = invested is None or line.invested is None
                values[instrument][day] = (
                    value + mark.value,
                    None if unknown else invested + line.invested,  # type: ignore[operator]
                    carried or not mark.priced,
                )
        for instrument, by_day in values.items():
            points = into.setdefault((d.account.id, instrument), {})
            for day, (value, invested, carried) in by_day.items():
                points[day] = Point(value, invested, carried, since, exchange[instrument])
        for instrument, (total, cost) in native_of[snapshot].items():
            points = foreign.setdefault((d.account.id, instrument), {})
            for day in wanted:
                points[day] = Point(total, cost, True, since)
        for instrument in held_before - held:
            into[(d.account.id, instrument)][since] = Point(
                ZERO, ZERO, False, since, exchange[instrument]
            )
            if (d.account.id, instrument) in foreign:
                foreign[(d.account.id, instrument)][since] = Point(ZERO, ZERO, False, since)
        held_before = held
    if closed and closed <= as_of:
        for instrument in held_before:
            into[(d.account.id, instrument)][closed] = Point(
                ZERO, ZERO, False, closed, exchange[instrument]
            )
            if (d.account.id, instrument) in foreign:
                foreign[(d.account.id, instrument)][closed] = Point(ZERO, ZERO, False, closed)


async def rows(
    db: AsyncSession, data: Sequence[perf.AccountData], level: str, as_of: date,
    cuts: Collection[date], days: Collection[date],
) -> list[Row]:  # fmt: skip
    """Each holding or asset class held on the day, biggest first."""
    today = today_ist()
    wanted = sorted(set(days) | set(cuts))
    holidays = (await db.execute(select(MarketHoliday.holiday_date))).scalars()
    calendar = Calendar(
        frozenset(holidays), await app_settings.whole_number(db, "stale_price_days")
    )
    merged = await merges(db)
    points: Points = {}
    foreign: Points = {}
    currencies: dict[uuid.UUID, str] = {}
    for d in data:
        if d.account.is_advised:
            await _account_points(
                db, d, wanted, as_of, today, calendar, merged, points, foreign, currencies
            )
    found = await db.execute(
        select(Instrument.id, Instrument.name, Instrument.asset_class).where(
            Instrument.id.in_({instrument for _, instrument in points})
        )
    )
    known = {key: (name, kind) for key, name, kind in found}
    closed = {d.account.id: d.closed(today) for d in data}
    groups: dict[str, list[Member]] = defaultdict(list)
    labels: dict[str, str] = {}
    worth: dict[str, Decimal] = defaultdict(lambda: ZERO)
    native: dict[str, list[Member]] = defaultdict(list)
    currency_of: dict[str, str] = {}
    for (account, instrument), series in points.items():
        name, kind = known[instrument]
        if kind in LEFT_OUT:
            continue
        key = str(instrument) if level == "holding" else kind
        labels[key] = name if level == "holding" else kind
        groups[key].append(Member(points=series, newest=as_of, closed=closed[account]))
        # An asset class can mix currencies, so only a holding has a figure of its own.
        if level == "holding" and (own := foreign.get((account, instrument))):
            native[key].append(Member(points=own, newest=as_of, closed=closed[account]))
            currency_of[key] = currencies[instrument]
        # What it is worth now: from the newest day it has, unless it has gone.
        if as_of in series:
            worth[key] += series[as_of].value
    order = sorted(groups, key=lambda k: (-worth[k], labels[k].casefold()))
    return [
        Row(key, labels[key], groups[key], currency_of.get(key), native.get(key, []))
        for key in order
        if worth[key] > 0
    ]


async def client_holdings(
    db: AsyncSession, client_id: uuid.UUID, level: str, as_of: date | None
) -> dict[str, Any]:
    """The client's returns by holding or by asset class, before CREST's fee."""
    client = await perf.client_of(db, client_id)
    today = today_ist()
    day = min(as_of or today, today)
    data = await perf.accounts_of(db, client_id=client_id)
    periods, cuts, tolerance = await perf.read(db, data, day)
    first = min((d.first for d in data if d.first), default=day)
    against = await perf.benchmarking(db, client.default_benchmark_id, first)
    found = []
    if periods:
        needed = perf.days_needed(periods, cuts, tolerance)
        found = await rows(db, data, level, day, cuts, needed)
    return {
        "clientId": str(client.id),
        "asOfDate": day.isoformat(),
        "benchmarkId": str(against.id) if against.id else None,
        "benchmarkName": against.name,
        "benchmarkLoaded": bool(against.values),
        "updating": False,
        "accountsWithoutFeeTerms": [],
        "accountsWithEstimatedFlows": [],
        "accountsWaitingForHoldings": [],
        "periods": [p.code for p in periods],
        "rows": [_view(level, row, periods, cuts, tolerance, against) for row in found],
        "history": [],
    }  # fmt: skip


def _view(
    level: str, row: Row, periods: Sequence[Period], cuts: Collection[date], tolerance: int,
    against: perf.Benchmarking,
) -> dict[str, Any]:  # fmt: skip
    out = perf.row(
        level, row.key, row.label, True,
        perf.returns_of(row.members, periods, cuts, tolerance, against),
    )  # fmt: skip
    if row.native:
        # The benchmark is in rupees, so it is not set against a figure in another currency.
        none = perf.Benchmarking(None, None, [])
        out["currency"] = row.currency
        out["nativeReturns"] = perf.returns_of(row.native, periods, cuts, tolerance, none)
    return out
