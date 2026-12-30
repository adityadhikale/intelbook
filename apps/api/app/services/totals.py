"""Returns and value across clients: products and the whole firm (PLAN.md §12.2, §15 screens 3
and 13).

The firm's returns take every account, so the worker works them out after values, fees or
benchmarks change and keeps them in ib_performance_cache. A product's are worked out when its page
is read. An account counts towards the product in its Product field; without one, towards its only
running investment.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.analytics.combined import Member, Outcome, calculate
from app.analytics.periods import months_before
from app.analytics.returns import ZERO
from app.core.roles import Role, role_allows
from app.models.account import Account
from app.models.advisory import ActionItem
from app.models.client import Client
from app.models.derived import PerformanceCache
from app.models.holdings import HoldingLine
from app.models.instrument import Instrument
from app.models.job import Job
from app.models.product import ClientInvestment, Product
from app.models.upload import Upload
from app.services import app_settings, jobs, portfolio
from app.services import performance as perf
from app.services.prices import NO_QUANTITY_SHEET, PRICED_CLASSES, closes_for, merges
from app.services.products import get_product

JOB = "performance_totals"
FIRM = "firm"
FIRM_ID = uuid.UUID(int=0)
METHOD = "modified_dietz"
LIMIT = Decimal(9999)  # what NUMERIC(12,8) holds
TOP = 5
STALE_PRICE = timedelta(days=7)
DUE_WITHIN = timedelta(days=14)
LIST_LIMIT = 20

Factory = async_sessionmaker[AsyncSession]


async def queue(db: AsyncSession) -> None:
    """Ask for the firm's returns again; the caller commits it with the change. One job that
    still waits is enough."""
    waiting = await db.execute(
        select(Job.id)
        .where(Job.job_type == JOB, Job.status == "queued", Job.attempts == 0)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if waiting.first() is None:
        await jobs.enqueue(db, JOB, {}, commit=False)


async def _firm_returns(
    db: AsyncSession, data: list[perf.AccountData], day: date
) -> tuple[list[tuple[str, Outcome, Decimal | None]], perf.Benchmarking]:
    advised = [d for d in data if d.account.is_advised]
    periods, cuts, tolerance = await perf.read(db, advised, day)
    first = min((d.first for d in advised if d.first), default=day)
    against = await perf.benchmarking(db, None, first)
    found = calculate(perf.members(advised, day), periods, cuts, tolerance)
    return [(p.code, found[p.code], against.of(found[p.code], p.code)) for p in periods], against


def _stored(value: Decimal | None) -> Decimal | None:
    return value if value is not None and abs(value) <= LIMIT else None


async def recompute(factory: Factory) -> None:
    """Work out the firm's returns for today and store them in place of the earlier ones."""
    day = portfolio.today_ist()
    async with factory() as db:
        returns, _ = await _firm_returns(db, await perf.accounts_of(db), day)
        await db.execute(
            delete(PerformanceCache).where(
                PerformanceCache.entity_type == FIRM, PerformanceCache.entity_id == FIRM_ID
            )
        )
        for code, outcome, benchmark in returns:
            for basis, value in (("gross", outcome.value), ("net", outcome.net)):
                db.add(
                    PerformanceCache(
                        entity_type=FIRM, entity_id=FIRM_ID, period_code=code, as_of_date=day,
                        method=METHOD, basis=basis, value=_stored(value),
                        benchmark_value=_stored(benchmark),
                        xirr=_stored(outcome.xirr) if basis == "gross" else None,
                        data_quality="insufficient" if value is None else outcome.quality,
                        start_date=outcome.start, end_date=outcome.end, partial=outcome.partial,
                        large_flow=outcome.large_flow, guessed_flows=outcome.guessed_flows,
                    )
                )  # fmt: skip
        await db.commit()


async def _cached(
    db: AsyncSession,
) -> tuple[list[dict[str, Any]], date | None, datetime | None]:
    """The stored returns of the firm, in the order of the periods."""
    rows = (
        await db.execute(
            select(PerformanceCache).where(
                PerformanceCache.entity_type == FIRM, PerformanceCache.entity_id == FIRM_ID
            )
        )
    ).scalars().all()  # fmt: skip
    if not rows:
        return [], None, None
    day = rows[0].as_of_date
    by_key = {(r.period_code, r.basis): r for r in rows}
    first = min((r.start_date for r in rows if r.period_code == "SI" and r.start_date), default=day)
    out = []
    for period in perf.periods_for(day, min(first, day - timedelta(days=1))):
        gross, net = by_key.get((period.code, "gross")), by_key.get((period.code, "net"))
        if gross is None or net is None:
            continue
        out.append(
            {
                "period": period.code,
                "value": perf.percent(gross.value),
                "net": perf.percent(net.value),
                "xirr": perf.percent(gross.xirr),
                "benchmark": perf.percent(gross.benchmark_value),
                "quality": gross.data_quality,
                "start": gross.start_date.isoformat() if gross.start_date else None,
                "end": gross.end_date.isoformat() if gross.end_date else None,
                "partial": gross.partial,
                "largeFlow": gross.large_flow,
                "estimatedFlows": gross.guessed_flows,
            }
        )
    return out, day, max(r.computed_at for r in rows)


# --- Which product an account belongs to -------------------------------------------------------


async def products_of(db: AsyncSession, day: date) -> dict[uuid.UUID, uuid.UUID]:
    """account → product: the account's Product field, else its only running investment."""
    own = await db.execute(
        select(Account.id, Account.product_id).where(Account.is_deleted.is_(False))
    )
    fields = {account: product for account, product in own}
    running = await db.execute(
        select(ClientInvestment.account_id, ClientInvestment.product_id)
        .where(
            ClientInvestment.is_deleted.is_(False),
            ClientInvestment.start_date <= day,
            or_(ClientInvestment.end_date.is_(None), ClientInvestment.end_date > day),
        )
        .distinct()
    )
    invested: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for account, product in running:
        invested[account].add(product)
    return {
        account: product or next(iter(invested[account]))
        for account, product in fields.items()
        if product or len(invested.get(account, ())) == 1
    }


def _latest_stint(spans: Sequence[tuple[date, date | None]]) -> tuple[date, date | None]:
    """The last unbroken run of investments: (from, until); None: not ended. An end date is the
    first day outside."""
    ordered = sorted(spans, key=lambda x: x[0])
    since, until = ordered[0]
    for start, end in ordered[1:]:
        if until is not None and start > until:
            since, until = start, end
        elif until is not None:
            until = None if end is None else max(until, end)
    return since, until


async def _windows(
    db: AsyncSession, product_id: uuid.UUID, day: date
) -> dict[uuid.UUID, tuple[date | None, date | None]]:
    """account → (from, until) it counts in the product's history. An account with the product in
    its Product field counts as a whole. Another counts for its latest unbroken stretch in the
    product, ended or not, from the day no other product was running in it."""
    accounts = await db.execute(
        select(Account.id, Account.product_id).where(Account.is_deleted.is_(False))
    )
    fields = {account: product for account, product in accounts}
    rows = await db.execute(
        select(
            ClientInvestment.account_id, ClientInvestment.product_id,
            ClientInvestment.start_date, ClientInvestment.end_date,
        ).where(ClientInvestment.is_deleted.is_(False), ClientInvestment.start_date <= day)
    )  # fmt: skip
    invested: dict[uuid.UUID, list[tuple[uuid.UUID, date, date | None]]] = defaultdict(list)
    for account, product, start, end in rows:
        if end is None or end > start:  # ended the day it began: no day in it
            invested[account].append((product, start, end))
    out: dict[uuid.UUID, tuple[date | None, date | None]] = {}
    for account, field in fields.items():
        if field == product_id:
            out[account] = (None, None)
            continue
        mine = [(s, e) for p, s, e in invested.get(account, []) if p == product_id]
        if field is not None or not mine:
            continue
        since, end = _latest_stint(mine)
        until = None if end is None or end > day else end
        # Days shared with another product belong to neither: count from when it left.
        for p, s, e in invested[account]:
            if p != product_id and s < (until or date.max) and (e is None or e > since):
                since = date.max if e is None or e > (until or day) else e
        if since < (until or date.max):
            out[account] = (since, until)
    return out


# --- Values at market prices -------------------------------------------------------------------


async def _groups(db: AsyncSession, data: Sequence[perf.AccountData], day: date) -> list[Any]:
    """Today's holdings of the accounts that are open, added up as the client pages do."""
    ids = [d.account.id for d in data if d.account.closed_on is None or d.account.closed_on > day]
    snaps = await portfolio.latest_snapshots(db, ids, day)
    facts = [
        portfolio.AccountFacts(d.account, d.holder, snaps.get(d.account.id))
        for d in data
        if d.account.id in snaps
    ]
    groups, _ = await portfolio.group_totals(db, facts, day)
    return groups


def _money(value: Decimal) -> str:
    return format(value, ".2f")


def _sum(groups: Sequence[Any]) -> Decimal:
    return sum((g.totals.value for g in groups), ZERO)


# --- Product page ------------------------------------------------------------------------------


def _member(d: perf.AccountData, day: date) -> Member:
    """In a product the whole account counts; CREST charges only where it advises."""
    advised = d.account.is_advised
    return perf.member(d, day, charged=advised, free=not advised)


async def product_performance(
    db: AsyncSession, product_id: uuid.UUID, as_of: date | None
) -> dict[str, Any]:
    product = await get_product(db, product_id)
    today = portfolio.today_ist()
    day = min(as_of or today, today)
    windows = await _windows(db, product_id, day)
    data = await perf.accounts_of(db, ids=list(windows)) if windows else []
    # The whole of each account is in the product, advised or not.
    for d in data:
        d.whole = True
        d.since, d.until = windows[d.account.id]
    # Those in it on the day: an ended investment is only part of the history.
    current = [d for d in data if d.until is None]
    ids = [d.account.id for d in current]
    periods, cuts, tolerance = await perf.read(db, data, day)
    first = min((d.first for d in data if d.first), default=day)
    against = await perf.benchmarking(db, product.benchmark_id, first)

    def returns(group: Sequence[perf.AccountData]) -> list[dict[str, Any]]:
        members = [_member(d, day) for d in group if d.points or d.pending]
        return perf.returns_of(members, periods, cuts, tolerance, against)

    values: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for group in await _groups(db, current, day):
        values[group.account_id] += group.totals.value
    investments = (
        await db.execute(
            select(ClientInvestment).where(
                ClientInvestment.product_id == product_id,
                ClientInvestment.is_deleted.is_(False),
                ClientInvestment.account_id.in_(ids),
                ClientInvestment.start_date <= day,
                or_(ClientInvestment.end_date.is_(None), ClientInvestment.end_date > day),
            )
        )
    ).scalars().all()  # fmt: skip
    by_client: dict[uuid.UUID, list[perf.AccountData]] = defaultdict(list)
    for d in data:
        by_client[d.client.id].append(d)
    investors = []
    for client_id, group in by_client.items():
        now = [d for d in group if d.until is None]
        if not now:
            continue
        mine = {d.account.id for d in now}
        own = [i for i in investments if i.account_id in mine]
        fees = []
        for d in now:
            terms = d.terms(day) if d.account.is_advised else None
            if terms is not None:
                fees.append((terms.running_pct, terms.performance_pct))
        investors.append(
            {
                "clientId": str(client_id),
                "clientCode": group[0].client.client_code,
                "clientName": group[0].client.name,
                "accounts": len(now),
                "value": _money(sum((values[a] for a in mine), ZERO)),
                "committed": _amount(i.committed_amount for i in own),
                "subscribed": _amount(i.subscribed_amount for i in own),
                # One figure only when every account has the same terms.
                "crestFeePct": _same(f[0] for f in fees) if len(fees) == len(now) else None,
                "crestPerformancePct": (
                    _same(f[1] for f in fees) if len(fees) == len(now) else None
                ),
                "returns": returns(group),
            }
        )
    investors.sort(key=lambda x: (-Decimal(str(x["value"])), str(x["clientName"]).casefold()))
    return {
        "productId": str(product.id),
        "asOfDate": day.isoformat(),
        "benchmarkId": str(against.id) if against.id else None,
        "benchmarkName": against.name,
        "benchmarkLoaded": bool(against.values),
        "aum": _money(sum(values.values(), ZERO)),
        "accountCount": len(current),
        "returns": returns(data),
        "investors": investors,
        "history": await perf.history(db, data, day),
        "updating": any(d.pending for d in data),
    }


def _amount(values: Any) -> str | None:
    found = [v for v in values if v is not None]
    return _money(sum(found, ZERO)) if found else None


def _same(values: Any) -> str | None:
    found = set(values)
    return format(found.pop(), ".4f") if len(found) == 1 else None


# --- Firm dashboard ----------------------------------------------------------------------------


async def top_movers(
    db: AsyncSession, data: Sequence[perf.AccountData], day: date
) -> dict[str, list[dict[str, Any]]]:
    """The instruments whose price change over the last month moved today's advised holdings
    most. A holding without a market price, or with an unexplained fall, is left out."""
    advised = [d for d in data if d.account.is_advised]
    ids = [
        d.account.id for d in advised if d.account.closed_on is None or d.account.closed_on > day
    ]
    snaps = await portfolio.latest_snapshots(db, ids, day)
    merged = await merges(db)
    rows = await db.execute(
        select(HoldingLine.instrument_id, HoldingLine.quantity)
        .join(Instrument, Instrument.id == HoldingLine.instrument_id)
        .where(
            HoldingLine.snapshot_id.in_([s.id for s in snaps.values()]),
            HoldingLine.is_deleted.is_(False),
            HoldingLine.is_advised.is_(True),
            HoldingLine.currency == "INR",
            HoldingLine.source_sheet.is_distinct_from(NO_QUANTITY_SHEET),
            Instrument.asset_class.in_(PRICED_CLASSES),
        )
    )
    held: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    for instrument, quantity in rows:
        held[instrument] += quantity
    before = months_before(day, 1)
    closes = await closes_for(db, set(held), before - STALE_PRICE, day, merged)
    moves: list[tuple[Decimal, uuid.UUID, Decimal]] = []
    for instrument, quantity in held.items():
        series = closes.get(instrument, [])
        then = next((c for c in reversed(series) if c.day <= before), None)
        now = series[-1] if series else None
        if then is None or now is None or now.day < day - STALE_PRICE or now.day <= then.day:
            continue
        if any(c.fell_from is not None for c in series if c.day > then.day):
            continue  # a split or bonus, or a fall to be checked
        effect = quantity * (now.value - then.value)
        if effect:
            moves.append((effect, instrument, now.value / then.value - 1))
    moves.sort()
    chosen = moves[-TOP:][::-1] + moves[:TOP]
    names = {
        key: name
        for key, name in await db.execute(
            select(Instrument.id, Instrument.name).where(Instrument.id.in_([m[1] for m in chosen]))
        )
    }

    def view(found: tuple[Decimal, uuid.UUID, Decimal]) -> dict[str, Any]:
        effect, instrument, change = found
        return {
            "instrumentId": str(instrument),
            "name": names.get(instrument, ""),
            "changePct": perf.percent(change),
            "effect": _money(effect),
        }

    return {
        "up": [view(m) for m in moves[::-1] if m[0] > 0][:TOP],
        "down": [view(m) for m in moves if m[0] < 0][:TOP],
    }


async def dashboard(db: AsyncSession, role: Role) -> dict[str, Any]:
    day = portfolio.today_ist()
    data = await perf.accounts_of(db)
    advised = [d for d in data if d.account.is_advised]
    await perf.read_days(db, data, day)
    groups = await _groups(db, data, day)
    counted = [g for g in groups if g.advised]
    by_class: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for g in counted:
        by_class[g.asset_class] += g.totals.value
    mapping = await products_of(db, day)
    by_product: dict[uuid.UUID, Decimal] = defaultdict(lambda: ZERO)
    holders: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    client_of = {d.account.id: d.client.id for d in data}
    for g in groups:
        if (product := mapping.get(g.account_id)) is not None:
            by_product[product] += g.totals.value
            holders[product].add(client_of[g.account_id])
    product_names = {
        p.id: p.name
        for p in (await db.execute(select(Product).where(Product.is_deleted.is_(False)))).scalars()
    }
    active = (
        await db.execute(
            select(Client.id).where(Client.is_deleted.is_(False), Client.status == "active")
        )
    ).scalars().all()  # fmt: skip
    returns, computed_day, computed_at = await _cached(db)
    # A line without a cost would make the total look smaller than it is.
    invested = (
        None
        if any(g.totals.lines_without_cost for g in counted)
        else _money(sum((g.totals.invested for g in counted), ZERO))
    )
    out: dict[str, Any] = {
        "asOfDate": day.isoformat(),
        "advisedAum": _money(_sum(counted)),
        "advisedInvested": invested,
        "activeClients": len(active),
        "byAssetClass": [
            {"key": k, "value": _money(v)} for k, v in sorted(by_class.items(), key=lambda x: -x[1])
        ],
        "byProduct": [
            {
                "productId": str(k),
                "name": product_names.get(k, ""),
                "value": _money(v),
                "clients": len(holders[k]),
            }
            for k, v in sorted(by_product.items(), key=lambda x: -x[1])
            if k in product_names
        ],
        "returns": returns,
        "returnsAsOf": computed_day.isoformat() if computed_day else None,
        "returnsComputedAt": computed_at.isoformat() if computed_at else None,
        "accountsWithoutFeeTerms": sum(
            1
            for d in advised
            if d.snapshots and d.account.closed_on is None and d.terms(day) is None
        ),
        "accountsWaitingForHoldings": [
            _account(d, None, day) for d in perf.waiting_for_holdings(advised)[:LIST_LIMIT]
        ],
        "history": await perf.history(db, advised, day),
        "topMovers": await top_movers(db, data, day),
        "benchmarkName": perf.DEFAULT_BENCHMARK,
    }
    stale_days = await app_settings.whole_number(db, "stale_account_days")
    stale = sorted(
        (
            d
            for d in data
            if d.account.closed_on is None
            and d.snapshots
            and (day - d.snapshots[-1]).days > stale_days
        ),
        key=lambda d: d.snapshots[-1],
    )
    out["staleCount"] = len(stale)
    out["staleAccounts"] = [_account(d, d.snapshots[-1], day) for d in stale[:LIST_LIMIT]]
    out["actionsDue"] = await _actions_due(db, day)
    if role_allows(role, Role.ANALYST):
        waiting = (
            await db.execute(
                select(Upload.id).where(Upload.status == "review_required")
            )
        ).scalars().all()  # fmt: skip
        out["uploadsAwaitingReview"] = len(waiting)
    if role_allows(role, Role.ADMIN):
        unverified = (
            await db.execute(
                select(Instrument.id).where(
                    Instrument.status == "unverified", Instrument.is_deleted.is_(False)
                )
            )
        ).scalars().all()  # fmt: skip
        out["unverifiedInstruments"] = len(unverified)
    return out


def _account(d: perf.AccountData, as_of: date | None, day: date) -> dict[str, Any]:
    return {
        "clientId": str(d.client.id),
        "clientCode": d.client.client_code,
        "clientName": d.client.name,
        "accountId": str(d.account.id),
        "accountCode": d.account.account_code,
        "asOfDate": as_of.isoformat() if as_of else None,
        "ageDays": (day - as_of).days if as_of else None,
    }


async def _actions_due(db: AsyncSession, day: date) -> list[dict[str, Any]]:
    rows = await db.execute(
        select(
            ActionItem.id, ActionItem.title, ActionItem.due_date, ActionItem.status,
            Client.id, Client.name,
        )
        .join(Client, Client.id == ActionItem.client_id)
        .where(
            ActionItem.is_deleted.is_(False),
            Client.is_deleted.is_(False),
            ActionItem.status.in_(("not_started", "in_progress")),
            ActionItem.due_date <= day + DUE_WITHIN,
        )
        .order_by(ActionItem.due_date, ActionItem.id)
        .limit(LIST_LIMIT)
    )  # fmt: skip
    return [
        {
            "id": str(key),
            "title": title,
            "dueDate": due.isoformat(),
            "overdue": due < day,
            "clientId": str(client_id),
            "clientName": client_name,
        }
        for key, title, due, _status, client_id, client_name in rows
        if due is not None
    ]
