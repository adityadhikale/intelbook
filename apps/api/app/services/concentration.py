"""Holdings across every client (PLAN.md §17, Analytics): what the firm holds most of, which
instruments several clients hold, which clients are above a limit, and who holds one
instrument. Advised holdings only, except the list of who holds an instrument."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.analytics import aggregate as agg
from app.analytics import valuation as val
from app.models.client import Client
from app.services import performance as perf
from app.services import portfolio
from app.services.instruments import get_instrument
from app.services.prices import merges, survivor

SHOWN = 100  # holdings listed; the shares are of all of them


async def _held(
    db: AsyncSession, day: date, instruments: Collection[uuid.UUID] | None = None
) -> tuple[list[val.Line], dict[uuid.UUID, tuple[portfolio.AccountFacts, Client]]]:  # fmt: skip
    """Every line of every open account of a live client, and the account and client of each.
    A merged instrument is the one it became."""
    data = [
        d
        for d in await perf.accounts_of(db)
        if d.account.closed_on is None or d.account.closed_on > day
    ]
    snaps = await portfolio.latest_snapshots(db, [d.account.id for d in data], day)
    of = {
        d.account.id: (
            portfolio.AccountFacts(d.account, d.holder, snaps.get(d.account.id)),
            d.client,
        )
        for d in data
    }
    lines = await portfolio.load_lines(db, [f for f, _ in of.values()], day, instruments)
    return await portfolio.as_survivors(db, lines), of


async def firm(db: AsyncSession) -> dict[str, Any]:
    day = portfolio.today_ist()
    lines, of = await _held(db, day)
    advised, _ = val.split(lines)
    limit = await portfolio.limits(db)
    found = agg.concentration(agg.consolidate(advised), agg.Limits())
    over = []
    by_client = val.group_by(advised, lambda x: of[x.account_id][1].id)
    clients = {c.id: c for _, c in of.values()}
    for key, own in by_client.items():
        client = clients[key]
        for breach in agg.concentration(agg.consolidate(own), limit).breaches:
            over.append(
                {
                    "clientId": str(client.id),
                    "clientCode": client.client_code,
                    "clientName": client.name,
                    **portfolio.breach_view(breach),
                }
            )
    over.sort(key=lambda r: (-Decimal(r["weightPct"]), r["clientCode"]))
    num = portfolio._num

    def weight(value: Decimal) -> str | None:
        return num(agg.share(value, found.gross), 2)

    def holders(pos: agg.Position) -> int:
        return len({of[x.account_id][1].id for x in pos.lines})

    # Every instrument that several clients hold is listed, however small.
    listed = [p for n, p in enumerate(found.held) if n < SHOWN or holders(p) > 1]
    return {
        "asOfDate": day.isoformat(),
        "basis": "Advised holdings of every client, without cash and payables.",
        "grossValue": num(found.gross),
        "clients": len(by_client),
        "instruments": len(found.held),
        "limits": portfolio.limits_view(limit),
        "positions": [
            {
                "instrumentId": str(p.instrument_id),
                "name": p.name,
                "isin": p.isin,
                "assetClass": p.asset_class,
                "sector": p.sector,
                "fundHouse": p.fund_house,
                "value": num(p.value),
                "weightPct": weight(p.value),
                "clients": holders(p),
                "accounts": p.accounts,
            }
            for p in listed
        ],
        "sectors": [{"name": s, "value": num(v), "weightPct": weight(v)} for s, v in found.sectors],
        "fundHouses": [
            {"name": s, "value": num(v), "weightPct": weight(v)} for s, v in found.houses
        ],
        "fundsWithoutHouse": found.funds_without_house,
        "breaches": over,
    }


async def holders_of(db: AsyncSession, instrument_id: uuid.UUID) -> dict[str, Any]:
    """Who holds an instrument now and how much, memo holdings included. One that was merged
    into another shows what the other one shows."""
    await get_instrument(db, instrument_id)
    day = portfolio.today_ist()
    merged = await merges(db)
    heir = survivor(instrument_id, merged)
    family = {heir, *(key for key in merged if survivor(key, merged) == heir)}
    lines, of = await _held(db, day, family)
    num = portfolio._num
    rows = []
    for x in lines:
        facts, client = of[x.account_id]
        rows.append(
            {
                "clientId": str(client.id),
                "clientCode": client.client_code,
                "clientName": client.name,
                "accountId": str(x.account_id),
                "accountCode": facts.account.account_code,
                "holderName": facts.holder.name,
                "advised": x.advised,
                "quantity": num(x.quantity),
                "value": num(x.value),
                "invested": num(x.invested),
                "holdingsDate": facts.snapshot.as_of_date.isoformat() if facts.snapshot else None,
            }
        )
    rows.sort(key=lambda r: (-Decimal(str(r["value"])), str(r["clientCode"])))
    return {
        "asOfDate": day.isoformat(),
        "clients": len({r["clientId"] for r in rows}),
        "quantity": num(sum((x.quantity for x in lines), Decimal(0))),
        "value": num(sum((x.value for x in lines), Decimal(0))),
        "holders": rows,
    }
