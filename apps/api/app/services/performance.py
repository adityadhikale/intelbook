"""Returns before and after CREST's fee, against a benchmark (PLAN.md §12.2 to §12.5).

A client's returns are worked out when the page is read, from the stored daily values of its
accounts. Product and firm returns span many clients, so the worker works them out and stores
them in ib_performance_cache (job `performance_totals`).

The manager's fees of a PMS or a fund are already in its values and are never taken off again.
The return after fees takes off CREST's fee: the terms of the account's investment where it has
any, else the client's own.
"""

from __future__ import annotations

import uuid
from bisect import bisect_right
from collections import defaultdict
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics.combined import Member, Outcome, Point, add_cost, calculate, restated
from app.analytics.fees import FeeTerms
from app.analytics.performance import Result as SeriesResult
from app.analytics.performance import comparable
from app.analytics.periods import (
    ROLLING,
    TO_DATE,
    Period,
    financial_quarter,
    financial_year,
    fy_start,
    period,
)
from app.analytics.returns import ZERO, Flow, benchmark_return
from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.derived import DailyValue
from app.models.holder import Holder
from app.models.holdings import CashFlow, HoldingLine, Snapshot
from app.models.job import Job
from app.models.market import Benchmark, BenchmarkValue
from app.models.product import ClientInvestment, FeeSchedule
from app.services import app_settings
from app.services.daily_values import JOB as RECOMPUTE_JOB
from app.services.portfolio import today_ist
from app.services.prices import merges, survivor

DEFAULT_BENCHMARK = "Nifty 500 TRI"
NO_FEE = FeeTerms()
DAY = timedelta(days=1)
DAILY_UP_TO = 92  # days: a longer chart shows weeks, and more than two years month ends
WEEKLY_UP_TO = 731


@dataclass
class AccountData:
    account: Account
    holder: Holder
    client: Client
    snapshots: list[date] = field(default_factory=list)
    first: date | None = None  # the first day with a stored value
    newest: date | None = None
    mixed: bool = False  # holds advised and other lines: flows come from the advised cost
    whole: bool = False  # count every line, as a product does
    flows: list[Flow] | None = None
    unknown_flows: list[date] = field(default_factory=list)
    own_terms: list[tuple[FeeSchedule, date | None]] = field(default_factory=list)
    client_terms: list[FeeSchedule] = field(default_factory=list)
    points: dict[date, Point] = field(default_factory=dict)
    since: date | None = None  # only the days from here on count (in a product)
    until: date | None = None  # and up to here: the investment in the product ended

    @property
    def pending(self) -> bool:
        """Has holdings, but no daily value yet: it must not silently be left out."""
        closed = self.account.closed_on
        held = self.snapshots and (closed is None or self.snapshots[0] < closed)
        return bool(held) and self.newest is None

    def closed(self, today: date) -> date | None:
        """The day it stopped counting: the account was closed, or the investment ended."""
        days = [d for d in (self.account.closed_on, self.until) if d and d <= today]
        return min(days, default=None)

    def terms(self, day: date) -> FeeTerms | None:
        """CREST's fee terms of a day; None when none were entered."""
        rows = [
            row
            for row, ended in self.own_terms
            if _applies(row, day) and (ended is None or day <= ended)
        ] or [row for row in self.client_terms if _applies(row, day)]
        if not rows:
            return None
        row = max(rows, key=lambda r: r.effective_from)
        return FeeTerms(
            running_pct=(row.operation_fee_pct or ZERO) + (row.management_fee_pct or ZERO),
            performance_pct=row.performance_fee_pct or ZERO,
            hurdle_pct=row.hurdle_pct or ZERO,
            high_water_mark=row.high_water_mark,
            catch_up=row.catch_up,
            annual=row.crystallisation != "on_exit",
        )


def _applies(row: FeeSchedule, day: date) -> bool:
    return row.effective_from <= day and (row.effective_to is None or day < row.effective_to)


def month_ends(start: date, end: date) -> list[date]:
    out: list[date] = []
    day = date(start.year, start.month, 1)
    while True:
        day = date(day.year + day.month // 12, day.month % 12 + 1, 1)
        if day - DAY > end:
            return out
        if day - DAY >= start:
            out.append(day - DAY)


def periods_for(as_of: date, first: date) -> list[Period]:
    """The periods of the page: to date, rolling, since the first holdings, the last financial
    year and the finished quarters of it and of this one."""
    out = [period(code, as_of) for code in (*TO_DATE, *ROLLING)]
    if first < as_of:
        out.append(Period("SI", first, as_of))
    this_year = fy_start(as_of).year
    out.append(financial_year(this_year - 1))
    for year in (this_year - 1, this_year):
        out += [q for n in range(1, 5) if (q := financial_quarter(year, n)).end < as_of]
    return out


async def accounts_of(
    db: AsyncSession, client_id: uuid.UUID | None = None, ids: Collection[uuid.UUID] | None = None
) -> list[AccountData]:
    """Live accounts (of one client, of a list, or all) without their values."""
    query = (
        select(Account, Holder, Client)
        .join(Holder, (Holder.id == Account.holder_id) & (Holder.client_id == Account.client_id))
        .join(Client, Client.id == Account.client_id)
        .where(
            Account.is_deleted.is_(False),
            Holder.is_deleted.is_(False),
            Client.is_deleted.is_(False),
        )
        .order_by(Client.client_code, Account.account_code)
    )
    if client_id is not None:
        query = query.where(Account.client_id == client_id)
    if ids is not None:
        query = query.where(Account.id.in_(list(ids)))
    rows = await db.execute(query)
    return [AccountData(a, h, c) for a, h, c in rows]


async def _facts(db: AsyncSession, data: list[AccountData], today: date) -> None:
    """Snapshot dates, the days valued, flows and fee terms of each account."""
    by_id = {d.account.id: d for d in data}
    ids = list(by_id)
    snaps = await db.execute(
        select(Snapshot.account_id, Snapshot.as_of_date)
        .where(
            Snapshot.account_id.in_(ids),
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
            Snapshot.as_of_date <= today,
        )
        .order_by(Snapshot.as_of_date)
    )
    for account_id, day in snaps:
        until = by_id[account_id].until
        if until is None or day <= until:
            by_id[account_id].snapshots.append(day)
    days = await db.execute(
        select(
            DailyValue.account_id,
            func.min(DailyValue.val_date),
            func.max(DailyValue.val_date),
            func.bool_or(DailyValue.advised_value_inr != DailyValue.market_value_inr),
        )
        .where(DailyValue.account_id.in_(ids), DailyValue.val_date <= today)
        .group_by(DailyValue.account_id)
    )
    for account_id, first, newest, mixed in days:
        d = by_id[account_id]
        d.first = max(first, d.since) if d.since else first
        d.newest = min(newest, d.until) if d.until else newest
        d.mixed = bool(mixed) and d.account.is_advised and not d.whole
    flows = await db.execute(
        select(CashFlow.account_id, CashFlow.flow_date, CashFlow.flow_type, CashFlow.amount_inr)
        .where(
            CashFlow.account_id.in_(ids),
            CashFlow.is_external.is_(True),
            CashFlow.is_deleted.is_(False),
            CashFlow.flow_date <= today,
        )
        .order_by(CashFlow.flow_date)
    )
    for account_id, day, kind, amount in flows:
        d = by_id[account_id]
        if d.mixed or (d.until and day > d.until):
            continue  # the recorded flows are of the whole account
        d.flows = [] if d.flows is None else d.flows
        if amount is None:
            d.unknown_flows.append(day)
            amount = ZERO  # still a day with money moving, for the holdings it is newer than
        d.flows.append(Flow(day, amount if kind == "deposit" else -amount))
    own = await db.execute(
        select(FeeSchedule, ClientInvestment.account_id, ClientInvestment.end_date)
        .join(ClientInvestment, ClientInvestment.id == FeeSchedule.scope_id)
        .where(
            FeeSchedule.scope == "client_investment",
            FeeSchedule.fee_party == "crest",
            FeeSchedule.is_deleted.is_(False),
            ClientInvestment.is_deleted.is_(False),
            ClientInvestment.account_id.in_(ids),
        )
    )
    for row, account_id, ended in own:
        by_id[account_id].own_terms.append((row, ended))
    shared = await db.execute(
        select(FeeSchedule).where(
            FeeSchedule.scope == "crest_client",
            FeeSchedule.fee_party == "crest",
            FeeSchedule.is_deleted.is_(False),
            FeeSchedule.scope_id.in_({d.client.id for d in data}),
        )
    )
    by_client: dict[uuid.UUID, list[FeeSchedule]] = defaultdict(list)
    for row in shared.scalars():
        by_client[row.scope_id].append(row)
    for d in data:
        d.client_terms = by_client.get(d.client.id, [])


async def _restated(
    db: AsyncSession, data: list[AccountData]
) -> dict[uuid.UUID, dict[date, Decimal]]:
    """account → snapshot date → how much of its change in rupee cost up to then is only the
    exchange rate, over the lines the account's returns count."""
    by_id = {d.account.id: d for d in data}
    rows = await db.execute(
        select(
            Snapshot.account_id, Snapshot.as_of_date, HoldingLine.instrument_id,
            HoldingLine.invested_native, HoldingLine.fx_rate, HoldingLine.is_advised,
        )
        .join(HoldingLine, HoldingLine.snapshot_id == Snapshot.id)
        .where(
            Snapshot.account_id.in_(list(by_id)),
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
            HoldingLine.is_deleted.is_(False),
            HoldingLine.currency != "INR",
            HoldingLine.invested_native.is_not(None),
        )
    )  # fmt: skip
    held: dict[uuid.UUID, dict[date, dict[uuid.UUID, tuple[Decimal, Decimal]]]] = {}
    merged = await merges(db)
    for account_id, day, instrument, cost, rate, advised in rows:
        d = by_id[account_id]
        if d.account.is_advised and not d.whole and not advised:
            continue
        of_day = held.setdefault(account_id, {}).setdefault(day, {})
        add_cost(of_day, survivor(instrument, merged), cost or ZERO, rate)
    out: dict[uuid.UUID, dict[date, Decimal]] = {}
    for account_id, days in held.items():
        total = ZERO
        before: dict[uuid.UUID, tuple[Decimal, Decimal]] = {}
        for day in by_id[account_id].snapshots:
            now = days.get(day, {})
            total += restated(before, now)
            out.setdefault(account_id, {})[day] = total
            before = now
    return out


async def _values(db: AsyncSession, data: list[AccountData], days: Collection[date],
                  today: date) -> None:  # fmt: skip
    """The points of each account on the days asked for. An advised account counts its advised
    lines only; any other account all of them."""
    by_id = {d.account.id: d for d in data}
    t = DailyValue
    rows = await db.execute(
        select(
            t.account_id, t.val_date, t.market_value_inr, t.invested_inr, t.advised_value_inr,
            t.advised_invested_inr, t.entered_value_inr,
        ).where(t.account_id.in_(list(by_id)), t.val_date.in_(list(days)), t.val_date <= today)
    )  # fmt: skip
    exchange = await _restated(db, data)
    for account_id, day, value, invested, advised, advised_invested, entered in rows:
        d = by_id[account_id]
        if (d.since and day < d.since) or (d.until and day > d.until):
            continue
        if d.account.is_advised and not d.whole:
            value, invested = advised, advised_invested
        held = bisect_right(d.snapshots, day)
        # The day of closing has no holdings of its own: it is a change, and complete.
        of = day if day == d.account.closed_on or not held else d.snapshots[held - 1]
        fx = exchange.get(account_id, {}).get(d.snapshots[held - 1], ZERO) if held else ZERO
        d.points[day] = Point(value, invested, entered > 0, of, fx)


async def read_days(db: AsyncSession, data: list[AccountData], today: date) -> None:
    """Snapshot dates, days valued, flows and fee terms, without the values themselves."""
    await _facts(db, data, today)


async def read(
    db: AsyncSession, data: list[AccountData], as_of: date
) -> tuple[list[Period], set[date], int]:
    """Fill the accounts with what their returns need: (periods, cut days, tolerance)."""
    today = today_ist()
    await _facts(db, data, today)
    tolerance = await app_settings.whole_number(db, "boundary_tolerance_days")
    # An account not worked out yet still has periods: they show as not available.
    held = [d.first for d in data if d.first]
    held += [max(d.snapshots[0], d.since or date.min) for d in data if d.snapshots]
    first = min(held, default=None)
    if first is None or first > as_of:
        return [], set(), tolerance
    periods = periods_for(as_of, first)
    cuts = set(month_ends(first, as_of)) | {as_of}
    for d in data:
        cuts.update(d.snapshots)
        cuts.update(day for day in (d.since, d.until) if day)
        if (closed := d.closed(today)) is not None:
            cuts.add(closed)
    cuts = {c for c in cuts if first <= c <= as_of}
    edges = [d.newest for d in data if d.newest]
    await _values(db, data, days_needed(periods, cuts, tolerance, edges), today)
    return periods, cuts, tolerance


def days_needed(
    periods: Sequence[Period], cuts: Collection[date], tolerance: int,
    others: Collection[date] = (),
) -> set[date]:  # fmt: skip
    """The days whose values the returns need: the cuts, and each boundary with the days before
    it that may stand in for it."""
    days = set(cuts)
    for edge in [e for p in periods for e in (p.start, p.end)] + list(others):
        days.update(edge - timedelta(days=n) for n in range(tolerance + 1))
    return days


def member(d: AccountData, as_of: date, *, charged: bool = True,
           free: bool = False) -> Member:  # fmt: skip
    """`charged`: CREST's terms apply. `free`: CREST charges nothing on it (an account outside its
    advice, counted in a product)."""
    today = today_ist()
    terms: Callable[[date], FeeTerms | None] | None = None
    if charged:
        terms = d.terms
    elif free:
        terms = lambda _day: NO_FEE  # noqa: E731
    return Member(
        points=d.points,
        # Not worked out yet: nothing can end a period.
        newest=date.min if d.newest is None else min(d.newest, as_of),
        closed=d.closed(today),
        flows=d.flows,
        unknown_flows=d.unknown_flows,
        terms=terms,
    )


def members(group: Sequence[AccountData], as_of: date) -> list[Member]:
    return [member(d, as_of) for d in group if d.points or d.pending]


@dataclass(frozen=True)
class Benchmarking:
    id: uuid.UUID | None
    name: str | None
    values: list[tuple[date, Decimal]]

    def of(self, outcome: Outcome, code: str) -> Decimal | None:
        if outcome.start is None or outcome.end is None:
            return None
        found = benchmark_return(self.values, outcome.start, outcome.end)
        dates = SeriesResult(None, "exact", outcome.start, outcome.end)
        return comparable(found, dates, code)


async def benchmarking(
    db: AsyncSession, benchmark_id: uuid.UUID | None, since: date
) -> Benchmarking:
    """The benchmark chosen, else Nifty 500 TRI, with its values from a week before `since`."""
    query = select(Benchmark.id, Benchmark.name).where(Benchmark.is_deleted.is_(False))
    found = None
    if benchmark_id is not None:
        found = (await db.execute(query.where(Benchmark.id == benchmark_id))).first()
    if found is None:
        found = (await db.execute(query.where(Benchmark.name == DEFAULT_BENCHMARK))).first()
    if found is None:
        return Benchmarking(None, None, [])
    values = await db.execute(
        select(BenchmarkValue.value_date, BenchmarkValue.value).where(
            BenchmarkValue.benchmark_id == found[0],
            BenchmarkValue.value_date >= since - 14 * DAY,
        )
    )
    return Benchmarking(found[0], found[1], [(day, value) for day, value in values])


def percent(value: Decimal | None) -> str | None:
    """A stored fraction as percentage points, as the rest of the API sends them."""
    if value is None:
        return None
    text = format(value * 100, ".4f")
    return "0.0000" if text == "-0.0000" else text


def outcome_view(code: str, o: Outcome, benchmark: Decimal | None) -> dict[str, Any]:
    return {
        "period": code,
        "value": percent(o.value),
        "net": percent(o.net),
        "xirr": percent(o.xirr),
        "benchmark": percent(benchmark),
        "quality": o.quality,
        "start": o.start.isoformat() if o.start else None,
        "end": o.end.isoformat() if o.end else None,
        "partial": o.partial,
        "largeFlow": o.large_flow,
        "estimatedFlows": o.guessed_flows,
    }


def returns_of(
    group: Sequence[Member], periods: Sequence[Period], cuts: Collection[date], tolerance: int,
    against: Benchmarking,
) -> list[dict[str, Any]]:  # fmt: skip
    found = calculate(group, periods, cuts, tolerance)
    return [outcome_view(p.code, found[p.code], against.of(found[p.code], p.code)) for p in periods]


def _chart_days(first: date, last: date) -> set[date]:
    span = (last - first).days
    if span <= DAILY_UP_TO:
        return {first + timedelta(days=n) for n in range(span + 1)}
    if span <= WEEKLY_UP_TO:
        return {last - timedelta(days=n) for n in range(0, span + 1, 7)} | {first}
    return set(month_ends(first, last)) | {first, last}


async def history(
    db: AsyncSession, data: Sequence[AccountData], as_of: date
) -> list[dict[str, Any]]:
    """The advised value and invested money over time, added up over the accounts. It ends where
    the open account with the oldest values ends."""
    today = today_ist()
    ids = [d.account.id for d in data if d.newest]
    firsts = [d.first for d in data if d.first]
    if not ids or not firsts:
        return []
    open_ones = [d.newest for d in data if d.newest and d.closed(today) is None]
    last = min(open_ones) if open_ones else max(d.newest for d in data if d.newest)
    first, last = min(firsts), min(last, as_of)
    if first > last:
        return []
    t = DailyValue
    whole = any(d.whole for d in data)
    worth = t.market_value_inr if whole else t.advised_value_inr
    cost = t.invested_inr if whole else t.advised_invested_inr
    rows = await db.execute(
        select(
            t.val_date,
            func.sum(worth),
            func.sum(cost),
            func.count().filter(cost.is_(None)),
        )
        .where(
            t.account_id.in_(ids),
            t.val_date.in_(list(_chart_days(first, last))),
            *[
                or_(
                    t.account_id != d.account.id,
                    t.val_date.between(d.since or date.min, d.until or date.max),
                )
                for d in data
                if d.since or d.until
            ],
        )
        .group_by(t.val_date)
        .order_by(t.val_date)
    )
    return [
        {
            "date": day.isoformat(),
            "value": format(value, ".2f"),
            "invested": None if unknown else format(invested, ".2f"),
        }
        for day, value, invested, unknown in rows.tuples()
    ]


async def _updating(db: AsyncSession, client_id: uuid.UUID) -> bool:
    found = await db.execute(
        select(Job.id)
        .where(
            Job.job_type == RECOMPUTE_JOB,
            Job.status.in_(("queued", "running")),
            Job.payload["client_id"].astext == str(client_id),
        )
        .limit(1)
    )
    return found.first() is not None


def waiting_for_holdings(data: Sequence[AccountData]) -> list[AccountData]:
    """Accounts with money recorded after their newest holdings: their value misses it."""
    return [
        d
        for d in data
        if d.flows and d.newest and d.snapshots and d.account.closed_on is None
        and d.flows[-1].day > d.snapshots[-1]
    ]  # fmt: skip


async def client_of(db: AsyncSession, client_id: uuid.UUID) -> Client:
    client = (
        await db.execute(select(Client).where(Client.id == client_id, Client.is_deleted.is_(False)))
    ).scalar_one_or_none()
    if client is None:
        raise AppError(404, "Client not found.")
    return client


def row(level: str, key: str | None, label: str, advised: bool,
         returns: list[dict[str, Any]]) -> dict[str, Any]:  # fmt: skip
    return {"level": level, "key": key, "label": label, "isAdvised": advised, "returns": returns}


async def client_performance(
    db: AsyncSession, client_id: uuid.UUID, as_of: date | None
) -> dict[str, Any]:
    """Returns of the client, its holders, sleeves and accounts. Everything but an account
    outside CREST advice counts the advised holdings only. Holdings and asset classes are asked
    for on their own (holding_returns)."""
    client = await client_of(db, client_id)
    today = today_ist()
    day = min(as_of or today, today)
    data = await accounts_of(db, client_id=client_id)
    periods, cuts, tolerance = await read(db, data, day)
    first = min((d.first for d in data if d.first), default=day)
    against = await benchmarking(db, client.default_benchmark_id, first)
    advised = [d for d in data if d.account.is_advised]

    def of(group: Sequence[AccountData]) -> list[dict[str, Any]]:
        return returns_of(members(group, day), periods, cuts, tolerance, against)

    rows = [row("client", str(client.id), client.name, True, of(advised))]
    holders: dict[uuid.UUID, list[AccountData]] = defaultdict(list)
    sleeves: dict[str | None, list[AccountData]] = defaultdict(list)
    for d in advised:
        holders[d.holder.id].append(d)
        sleeves[d.account.sleeve].append(d)
    rows += [
        row("holder", str(k), group[0].holder.name, True, of(group))
        for k, group in sorted(holders.items(), key=lambda x: x[1][0].holder.name.casefold())
    ]
    rows += [
        row("sleeve", k, k or "No sleeve", True, of(group))
        for k, group in sorted(sleeves.items(), key=lambda x: (x[0] or "~").casefold())
    ]
    for d in data:
        if not d.points and not d.pending:
            continue
        own = [member(d, day, charged=d.account.is_advised)]
        rows.append(
            row("account", str(d.account.id), d.account.account_code, d.account.is_advised,
                 returns_of(own, periods, cuts, tolerance, against))
        )  # fmt: skip
    charged = [d for d in advised if d.points]
    return {
        "clientId": str(client.id),
        "asOfDate": day.isoformat(),
        "benchmarkId": str(against.id) if against.id else None,
        "benchmarkName": against.name,
        "benchmarkLoaded": bool(against.values),
        "updating": await _updating(db, client_id) or any(d.pending for d in data),
        "accountsWithoutFeeTerms": [
            d.account.account_code
            for d in charged
            if d.closed(today) is None and d.terms(day) is None
        ],
        "accountsWithEstimatedFlows": [
            d.account.account_code for d in data if d.points and d.flows is None
        ],
        "accountsWaitingForHoldings": [d.account.account_code for d in waiting_for_holdings(data)],
        "periods": [p.code for p in periods],
        "rows": rows,
        "history": await history(db, advised, day),
    }
