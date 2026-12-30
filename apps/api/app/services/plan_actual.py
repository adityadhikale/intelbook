"""Plan against actual for one allocation plan (PLAN.md M7, §17): the plan's lines beside the
client's advised holdings on a day. The arithmetic is in `app.analytics.plan_actual`."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import plan_actual as maths
from app.analytics.valuation import Line, split
from app.models.account import Account
from app.models.advisory import AllocationPlan
from app.models.holder import Holder
from app.models.holdings import Snapshot
from app.models.product import Product
from app.services import portfolio
from app.services.allocation_plans import _live_lines, _load
from app.services.holders import _live_client
from app.services.totals import products_of


async def _late(db: AsyncSession, book: portfolio.Book, since: date) -> dict[uuid.UUID, date]:
    """Accounts whose first holdings are dated after the plan date, with that date."""
    rows = await db.execute(
        select(Snapshot.account_id, func.min(Snapshot.as_of_date))
        .where(
            Snapshot.account_id.in_([f.account.id for f in book.accounts]),
            Snapshot.status == "current",
            Snapshot.is_deleted.is_(False),
        )
        .group_by(Snapshot.account_id)
    )
    return {account: first for account, first in rows.all() if first > since}


async def _advised(db: AsyncSession, lines: list[Line]) -> list[Line]:
    """The advised lines; a merged instrument is the one it became, so both days match."""
    return await portfolio.as_survivors(db, split(lines)[0])


async def compare_plan(
    db: AsyncSession, plan: AllocationPlan, book: portfolio.Book
) -> dict[str, Any]:
    """`book` holds the client's holdings on the day to compare with."""
    day = book.as_of
    ahead = plan.plan_date > day
    then = (
        book if plan.plan_date >= day else await portfolio.load(db, plan.client_id, plan.plan_date)
    )
    # Each day by the products of that day: an account may have moved from one to another. One
    # without a clear product on the plan date is taken as in today's, so that money it already
    # held is not counted as added.
    products = await products_of(db, day)
    products_then = {**products, **(await products_of(db, min(plan.plan_date, day)))}
    lines = await _live_lines(db, plan.id)
    late = await _late(db, book, plan.plan_date)
    targets = [
        maths.Target(
            x.id, x.product_id, x.asset_class, x.holder_id, x.account_id, x.target_amount_inr,
            x.target_pct, x.line_type, x.deploy_by_date, x.status,
        )
        for x in lines
    ]  # fmt: skip
    found = maths.compare(
        targets,
        await _advised(db, book.lines),
        await _advised(db, then.lines),
        products,
        day,
        late,
        products_then,
    )
    product_names = {p.id: p.name for p in (await db.execute(select(Product))).scalars()}
    holders = {
        h.id: h
        for h in (
            await db.execute(select(Holder).where(Holder.client_id == plan.client_id))
        ).scalars()
    }
    codes = {
        a.id: a.account_code
        for a in (
            await db.execute(select(Account).where(Account.client_id == plan.client_id))
        ).scalars()
    }
    num = portfolio._num
    rows = []
    for x, r in zip(lines, found.results, strict=True):
        holder = holders.get(x.holder_id) if x.holder_id else None
        gap = (
            None
            if r.actual is None or x.target_amount_inr is None
            else (x.target_amount_inr - r.actual)
        )
        rows.append(
            {
                "lineId": str(x.id),
                "productId": str(x.product_id) if x.product_id else None,
                "productName": product_names.get(x.product_id) if x.product_id else None,
                "assetClass": x.asset_class,
                "holderName": holder.name if holder else None,
                "accountCode": codes.get(x.account_id) if x.account_id else None,
                "lineType": x.line_type,
                "lineStatus": x.status,
                "deployByDate": x.deploy_by_date.isoformat() if x.deploy_by_date else None,
                "deploymentTimeline": x.deployment_timeline,
                "basis": r.basis,
                "targetAmount": num(x.target_amount_inr),
                "actualAmount": num(r.actual),
                "gapAmount": num(gap),
                "targetPct": num(x.target_pct, 2),
                "actualPct": num(r.actual_pct, 2),
                "heldValue": num(r.value),
                "heldPct": num(r.share, 2),
                "state": r.state,
                "overdue": r.overdue,
                "costUnknown": r.cost_unknown,
                "overlaps": r.overlaps,
                "sharedScope": r.shared_scope,
                "lateAccounts": [
                    {"accountCode": codes.get(a, ""), "firstDate": late[a].isoformat()}
                    for a in r.late_accounts
                ],
            }
        )
    states = Counter(r.state for r in found.results)
    return {
        "planId": str(plan.id),
        "planName": plan.plan_name,
        "planDate": plan.plan_date.isoformat(),
        "versionNum": plan.version_num,
        "status": plan.status,
        "asOfDate": day.isoformat(),
        "planDateAhead": ahead,
        "advisedTotal": num(found.total),
        "notCoveredValue": num(found.not_covered),
        "counts": {
            "lines": len(rows) - states["dropped"],
            "reached": states["reached"],
            "partly": states["partly"],
            "notStarted": states["not_started"],
            "over": states["over"],
            "unknown": states["unknown"],
            "overdue": sum(r.overdue for r in found.results),
        },
        "lines": rows,
    }


async def vs_actual(
    db: AsyncSession, client_id: uuid.UUID, plan_id: uuid.UUID, as_of: date | None
) -> dict[str, Any]:
    await _live_client(db, client_id)
    plan = await _load(db, client_id, plan_id)
    return await compare_plan(db, plan, await portfolio.load(db, client_id, as_of))


async def active_plans(
    db: AsyncSession, client_id: uuid.UUID, as_of: date | None, book: portfolio.Book | None = None
) -> list[dict[str, Any]]:
    """Every active plan of the client beside its holdings, the newest first."""
    held = book or await portfolio.load(db, client_id, as_of)
    plans = (
        await db.execute(
            select(AllocationPlan)
            .where(
                AllocationPlan.client_id == client_id,
                AllocationPlan.is_deleted.is_(False),
                AllocationPlan.status == "active",
            )
            .order_by(AllocationPlan.plan_date.desc(), AllocationPlan.plan_name)
        )
    ).scalars()
    return [await compare_plan(db, plan, held) for plan in list(plans)]
