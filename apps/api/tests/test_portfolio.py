# ruff: noqa: F811
"""Valuation and consolidated holdings of a client (PLAN.md §12, §17). Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services.daily_values import recompute
from app.services.prices import mark_falls
from tests.db_support import APP_URL, OWNER_URL
from tests.test_upload_apply import _bytes, _commit, _fill
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    _download,
    _instrument,
    _new_client,
    _valid_isin,
    client,
    factory,
    files,
    fresh_schema,
    pytestmark,
    tokens,
    users,
)

DAY = date(2026, 12, 1)


def _get(
    client: TestClient, tokens: Tokens, cid: str, what: str, on: str, who: str = "viewer"
) -> Any:
    return client.get(f"{BASE}/clients/{cid}/{what}", params={"date": on}, headers=tokens[who])


async def _check_market_prices(
    client: TestClient, tokens: Tokens, cid: str, alpha: str, beta: str
) -> None:
    """Alpha: 16 advised and 4 memo, entered at 120 or more on 1 December. Beta: 5 at 160."""
    db = await connect(params_from_url(OWNER_URL))

    engine = create_async_engine(APP_URL)
    factory = session_factory(engine)

    async def price(instrument: str, day: date, close: int, source: str = "nse") -> None:
        await db.execute(
            "INSERT INTO ib_prices (instrument_id, price_date, source, close) "
            "VALUES ($1, $2, $3, $4)",
            uuid.UUID(instrument), day, source, close,
        )  # fmt: skip
        async with factory() as session:
            await mark_falls(session, source, [(uuid.UUID(instrument), day)])
            await session.commit()

    async def stored_days_equal_the_page() -> None:
        with patch("app.services.daily_values.today_ist", return_value=date(2027, 1, 10)):
            await recompute(factory, uuid.UUID(cid))
        rows = await db.fetch(
            "SELECT val_date, sum(market_value_inr) AS value, sum(advised_value_inr) AS advised, "
            "sum(stale_price_count) AS stale FROM ib_valuation_daily v "
            "JOIN ib_accounts a ON a.id = v.account_id WHERE a.client_id = $1 "
            "AND val_date >= '2026-12-27' GROUP BY 1 ORDER BY 1", uuid.UUID(cid),
        )  # fmt: skip
        assert len(rows) == 15
        for row in rows:
            v = _get(client, tokens, cid, "valuation", row["val_date"].isoformat()).json()["data"]
            total = Decimal(v["advised"]["value"]) + Decimal(v["memo"]["value"])
            assert (row["value"], row["stale"]) == (total, v["pricing"]["staleLines"])
            assert row["advised"] == Decimal(v["advised"]["value"])

    def seen(on: str) -> tuple[Any, Any]:
        v = _get(client, tokens, cid, "valuation", on).json()["data"]
        c = _get(client, tokens, cid, "consolidated", on).json()["data"]
        assert v["pricing"] == c["pricing"] and v["method"] == c["method"]
        assert v["advised"]["value"] == c["advisedTotal"]
        return v, c

    try:
        await price(alpha, date(2026, 11, 30), 999)  # older than the holdings: not used
        assert seen("2026-12-31")[0]["method"] == "entered"
        await price(alpha, date(2026, 12, 30), 150)
        await price(alpha, date(2026, 12, 30), 155, "bse")  # NSE comes first
        v, c = seen("2026-12-31")
        assert v["method"] == "marked" and v["pricing"] == {
            "lines": 4, "pricedLines": 3, "staleLines": 0, "linesToCheck": 0,
            "latestPriceDate": "2026-12-30",
        }  # fmt: skip
        assert v["advised"]["value"] == "2400.0000"  # 16 x 150
        assert v["advised"]["unrealisedPnl"] == "680.0000"
        assert v["memo"]["value"] == "1400.0000"  # 4 x 150, and Beta as entered (800)
        assert c["positions"][0]["priceDate"] == "2026-12-30"
        assert seen("2026-12-29")[0]["advised"]["value"] == "1920.0000"  # before the price
        assert seen("2027-01-31")[0]["pricing"]["staleLines"] == 3

        # A fund value from AMFI is not the price of a listed instrument.
        await price(alpha, date(2026, 12, 31), 100, "amfi")
        assert seen("2026-12-31")[0]["advised"]["value"] == "2400.0000"
        # A line from the sheet without quantities keeps its entered value.
        sheet = "UPDATE ib_holding_lines SET source_sheet = $2 WHERE instrument_id = $1"
        await db.execute(sheet, uuid.UUID(alpha), "Cash & Others")
        assert seen("2026-12-31")[0]["pricing"]["pricedLines"] == 0
        await db.execute(sheet, uuid.UUID(alpha), "Equity")

        await stored_days_equal_the_page()

        # A price that halves: a split, until the account's next snapshot.
        await price(alpha, date(2026, 12, 31), 75)
        v, c = seen("2026-12-31")
        assert v["advised"]["value"] == "1920.0000" and v["pricing"]["linesToCheck"] == 3
        assert c["positions"][0]["priceToCheck"] is True
        await stored_days_equal_the_page()

        # Prices follow a merge, and those loaded before it are kept.
        await db.execute(
            "UPDATE ib_instruments SET status = 'merged', merged_into_id = $2 WHERE id = $1",
            uuid.UUID(beta), uuid.UUID(alpha),
        )  # fmt: skip
        v, _ = seen("2026-12-30")
        assert v["memo"]["value"] == "1350.0000"  # 4 x 150 and 5 x 150
        await stored_days_equal_the_page()
    finally:
        await db.execute(
            "UPDATE ib_instruments SET status = 'active', merged_into_id = NULL WHERE id = $1",
            uuid.UUID(beta),
        )
        await db.close()
        await engine.dispose()


async def test_valuation_and_consolidated_holdings_from_the_current_snapshots(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    isin_a, isin_b = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    a = _instrument(client, tokens, name=f"Folio Alpha {tag} Ltd", isin=isin_a, sector="Textiles")
    b = _instrument(client, tokens, name=f"Folio Beta {tag} Ltd", isin=isin_b)
    cid, _ = _new_client(client, tokens)

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-1", "Holder Name": "Folio Holder", "Holder Type": "individual",
        "PAN": "ABCPE1234F",
    })  # fmt: skip
    for row, (code, advised, sleeve) in enumerate(
        [("ACC-1", "Y", "Core"), ("ACC-2", "N", "Core"), ("ACC-3", "Y", "Satellite")], start=2
    ):
        _fill(wb, "Accounts", row, {
            "Account Code": code, "Holder Code": "H-1", "Account Type": "demat",
            "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": advised,
            "Status": "active", "Sleeve": sleeve,
        })  # fmt: skip
    lines = [  # account, instrument, qty, avg cost, invested, value, line advised
        ("ACC-1", a, 10, 100, 1000, 1200, "Y"),
        ("ACC-1", b, 5, 200, 1000, 800, "N"),  # an advised account's memo line
        ("ACC-2", a, 4, 110, 440, 500, "Y"),  # a non-advised account: all memo
        ("ACC-3", a, 6, 120, 720, 720, "Y"),  # same stock, same holder, another cost
    ]
    for row, (acc, ins, qty, avg, inv, val, adv) in enumerate(lines, start=2):
        _fill(wb, "Equity", row, {
            "Account Code": acc, "As-of Date": DAY, "Instrument Name": ins["name"],
            "ISIN": ins["isin"], "Listed (Y/N)": "Y", "Quantity": qty, "Avg Cost (₹)": avg,
            "Invested (₹)": inv, "Current Value (₹)": val, "Advised (Y/N)": adv,
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text

    # Valuation: advised = ACC-1 Alpha (1200 on 1000) and ACC-3 Alpha (720 on 720).
    r = _get(client, tokens, cid, "valuation", "2026-12-31")
    assert r.status_code == 200, r.text
    v = r.json()["data"]
    assert (v["method"], v["dataQuality"], v["asOfDate"]) == ("entered", "exact", "2026-12-31")
    adv, memo = v["advised"], v["memo"]
    assert (adv["value"], adv["invested"], adv["unrealisedPnl"]) == (
        "1920.0000",
        "1720.0000",
        "200.0000",
    )
    assert adv["returnOnCostPct"] == "11.63"
    assert (memo["value"], memo["invested"], memo["unrealisedPnl"]) == (
        "1300.0000",
        "1440.0000",
        "-140.0000",
    )
    codes = {x["accountCode"]: x for x in v["accounts"]}
    assert codes["ACC-1"]["asOfDate"] == "2026-12-01" and codes["ACC-1"]["ageDays"] == 30
    assert codes["ACC-1"]["stale"] is False
    assert (
        codes["ACC-2"]["advised"]["value"] == "0.0000"
        and codes["ACC-2"]["memo"]["value"] == "500.0000"
    )
    sleeves = {x["label"]: x for x in v["bySleeve"]}
    assert sleeves["Core"]["advised"]["value"] == "1200.0000"
    assert sleeves["Satellite"]["advised"]["value"] == "720.0000"
    classes = {x["label"]: x for x in v["byAssetClass"]}
    assert classes["equity"]["advised"]["value"] == "1920.0000"
    assert [h["label"] for h in v["byHolder"]] == ["Folio Holder"]
    assert v["accountsWithoutData"] == []

    # A month later the account is stale (35 days); before the snapshot it has no data.
    late = _get(client, tokens, cid, "valuation", "2027-02-01").json()["data"]
    assert next(x for x in late["accounts"] if x["accountCode"] == "ACC-1")["stale"] is True
    # The limit is the Admin's setting, not a fixed 35 days.
    settings, admin = f"{BASE}/admin/settings", tokens["admin"]
    body = {"values": {"stale_account_days": 100}}
    assert client.put(settings, json=body, headers=admin).status_code == 200
    late = _get(client, tokens, cid, "valuation", "2027-02-01").json()["data"]
    assert next(x for x in late["accounts"] if x["accountCode"] == "ACC-1")["stale"] is False
    early = _get(client, tokens, cid, "valuation", "2026-11-01").json()["data"]
    assert sorted(early["accountsWithoutData"]) == ["ACC-1", "ACC-2", "ACC-3"]
    assert early["advised"]["value"] == "0.0000" and early["advised"]["returnOnCostPct"] is None

    # Consolidated: Alpha in two advised accounts at different costs; Beta is memo only.
    c = _get(client, tokens, cid, "consolidated", "2026-12-31").json()["data"]
    assert c["advisedTotal"] == "1920.0000"
    assert [p["name"] for p in c["positions"]] == [a["name"]]
    alpha = c["positions"][0]
    assert (alpha["value"], alpha["quantity"], alpha["accountCount"]) == ("1920.0000", "16.0000", 2)
    assert alpha["costDiffersForHolder"] is True
    assert [p["name"] for p in c["overlaps"]] == [a["name"]]
    assert [p["name"] for p in c["memo"]] == [b["name"], a["name"]]  # larger first
    conc = c["concentration"]
    assert conc["top10Pct"] == "100.00" and conc["largestStock"]["name"] == a["name"]
    assert conc["sectors"] == [{"sector": "Textiles", "value": "1920.0000", "weightPct": "100.00"}]
    assert conc["singleAmcPct"] is None and conc["fundHouses"] == [] and conc["breaches"] == []

    await _check_market_prices(client, tokens, cid, a["id"], b["id"])

    # Bad input and access.
    assert _get(client, tokens, str(uuid.uuid4()), "valuation", "2026-12-31").status_code == 404
    assert client.get(f"{BASE}/clients/{cid}/consolidated", params={"date": "nope"},
                      headers=tokens["viewer"]).status_code == 422  # fmt: skip
    assert client.get(f"{BASE}/clients/{cid}/valuation").status_code == 401
    assert (
        client.get(f"{BASE}/clients/{cid}/valuation", headers=tokens["viewer"]).status_code == 200
    )
