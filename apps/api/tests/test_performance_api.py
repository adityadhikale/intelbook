# ruff: noqa: F811
"""Returns of a client from the stored daily values (PLAN.md §12, §17). Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date
from io import BytesIO
from typing import Any
from unittest.mock import patch

from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services import totals
from app.services.daily_values import recompute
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

FIRST, SECOND = date(2026, 10, 31), date(2026, 11, 30)
TODAY = date(2026, 12, 15)


async def test_client_returns_before_and_after_fees_against_the_benchmark(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    a = _instrument(client, tokens, name=f"Perf Alpha {tag} Ltd",
                    isin=_valid_isin(uuid.uuid4().hex[:8]))  # fmt: skip
    b = _instrument(client, tokens, name=f"Perf Beta {tag} Ltd",
                    isin=_valid_isin(uuid.uuid4().hex[:8]))  # fmt: skip
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-1", "Holder Name": "Return Holder", "Holder Type": "individual",
        "PAN": "ABCPE1234F",
    })  # fmt: skip
    for row, (code, advised) in enumerate([("ACC-1", "Y"), ("ACC-2", "Y"), ("ACC-3", "N")], 2):
        _fill(wb, "Accounts", row, {
            "Account Code": code, "Holder Code": "H-1", "Account Type": "demat",
            "Provider": "Test Broker", "Currency": "INR", "Advised (Y/N)": advised,
            "Status": "active", "Sleeve": "Core",
        })  # fmt: skip
    lines = [  # account, day, instrument, invested, value, line advised
        ("ACC-1", FIRST, a, 1000, 1000, "Y"),
        ("ACC-1", FIRST, b, 500, 500, "N"),  # outside CREST advice: not in the client's return
        ("ACC-1", SECOND, a, 1000, 1100, "Y"),
        ("ACC-1", SECOND, b, 500, 900, "N"),
        ("ACC-2", FIRST, a, 3000, 3000, "Y"),
        ("ACC-3", FIRST, b, 200, 200, "Y"),
        ("ACC-3", SECOND, b, 200, 220, "Y"),
    ]
    for row, (acc, day, ins, invested, value, advised) in enumerate(lines, start=2):
        _fill(wb, "Equity", row, {
            "Account Code": acc, "As-of Date": day, "Instrument Name": ins["name"],
            "ISIN": ins["isin"], "Listed (Y/N)": "Y", "Quantity": 10, "Invested (₹)": invested,
            "Current Value (₹)": value, "Advised (Y/N)": advised,
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text

    def read() -> dict[str, Any]:
        with patch("app.services.performance.today_ist", return_value=TODAY):
            got = client.get(
                f"{BASE}/clients/{cid}/performance", params={"date": SECOND.isoformat()},
                headers=tokens["viewer"],
            )  # fmt: skip
        assert got.status_code == 200, got.text
        data: dict[str, Any] = got.json()["data"]
        return data

    def month(data: dict[str, Any], level: str, label: str | None = None) -> dict[str, Any]:
        row = next(
            x
            for x in data["rows"]
            if x["level"] == level and (label is None or x["label"] == label)
        )
        found: dict[str, Any] = next(x for x in row["returns"] if x["period"] == "1M")
        return found

    # Not worked out yet: no figure rather than a part of one.
    before = read()
    assert before["updating"] is True and month(before, "client")["value"] is None

    engine = create_async_engine(APP_URL)
    with patch("app.services.daily_values.today_ist", return_value=TODAY):
        await recompute(session_factory(engine), uuid.UUID(cid))
    await engine.dispose()

    data = read()
    got = month(data, "client")
    # 100 gained on 4,000 of advised holdings.
    assert (got["value"], got["net"], got["benchmark"]) == ("2.5000", None, None)
    assert (got["start"], got["end"], got["quality"]) == ("2026-10-31", "2026-11-30", "estimated")
    assert data["accountsWithoutFeeTerms"] == ["ACC-1", "ACC-2"]
    assert month(data, "holder")["value"] == month(data, "sleeve", "Core")["value"] == "2.5000"
    assert month(data, "account", "ACC-1")["value"] == "10.0000"
    assert month(data, "account", "ACC-3")["value"] == "10.0000"
    assert data["history"][-1] == {"date": "2026-11-30", "value": "4100.00", "invested": "4000.00"}

    benchmarks = client.get(f"{BASE}/benchmarks", headers=tokens["viewer"]).json()["data"]
    nifty = next(x["id"] for x in benchmarks if x["name"] == "Nifty 500 TRI")
    assert data["benchmarkId"] == nifty
    db = await connect(params_from_url(OWNER_URL))
    for day, value in ((FIRST, 100), (SECOND, 101)):
        await db.execute(
            "INSERT INTO ib_benchmark_values (benchmark_id, value_date, value) VALUES ($1,$2,$3) "
            "ON CONFLICT (benchmark_id, value_date) DO UPDATE SET value = $3",
            uuid.UUID(nifty), day, value,
        )  # fmt: skip
    await db.close()

    fee = {"feeParty": "crest", "managementFeePct": "3.65", "effectiveFrom": "2026-10-01"}
    path = f"{BASE}/clients/{cid}/fee-schedules"
    assert client.post(path, json=fee, headers=tokens["viewer"]).status_code == 403
    wrong = {**fee, "feeParty": "product_manager"}
    assert client.post(path, json=wrong, headers=tokens["analyst"]).status_code == 400
    made = client.post(path, json=fee, headers=tokens["analyst"])
    assert made.status_code == 201, made.text
    assert len(client.get(path, headers=tokens["viewer"]).json()["data"]) == 1

    data = read()
    got = month(data, "client")
    # 30 days at 0.01% a day: (97 on 1,000 and -9 on 3,000) on 4,000.
    assert (got["value"], got["net"], got["benchmark"]) == ("2.5000", "2.2000", "1.0000")
    assert data["accountsWithoutFeeTerms"] == []
    assert month(data, "account", "ACC-3")["net"] is None  # CREST charges nothing there

    def levels(level: str) -> dict[str, dict[str, Any]]:
        with patch("app.services.holding_returns.today_ist", return_value=TODAY):
            got = client.get(
                f"{BASE}/clients/{cid}/performance",
                params={"date": SECOND.isoformat(), "level": level},
                headers=tokens["viewer"],
            )  # fmt: skip
        assert got.status_code == 200, got.text
        return {
            r["label"]: next(x for x in r["returns"] if x["period"] == "1M")
            for r in got.json()["data"]["rows"]
        }

    # ACC-1 and ACC-2 both held Alpha; ACC-2 has no later holdings, so it stays at 3,000.
    by_holding = levels("holding")
    assert by_holding[a["name"]]["value"] == "2.5000"
    assert by_holding[a["name"]]["net"] is None
    assert b["name"] not in by_holding  # outside CREST advice everywhere it is held on the day
    assert levels("asset_class")["equity"]["value"] == "2.5000"

    unknown = {"defaultBenchmarkId": str(uuid.uuid4())}
    assert (
        client.put(f"{BASE}/clients/{cid}", json=unknown, headers=tokens["analyst"]).status_code
        == 400
    )
    other = next(x["id"] for x in benchmarks if x["name"] == "Nifty 50 TRI")
    changed = client.put(
        f"{BASE}/clients/{cid}", json={"defaultBenchmarkId": other}, headers=tokens["analyst"]
    )
    assert changed.json()["data"]["defaultBenchmarkId"] == other
    assert read()["benchmarkName"] == "Nifty 50 TRI"
    assert month(read(), "client")["benchmark"] is None  # none loaded for it

    # A product holds the whole of each account that is in it.
    made = client.post(
        f"{BASE}/products",
        json={"name": f"Perf PMS {tag}", "businessLine": "pms", "productType": "pms"},
        headers=tokens["admin"],
    )
    assert made.status_code == 201, made.text
    pid = made.json()["data"]["id"]
    accounts = client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["viewer"]).json()["data"]
    acc = next(x["id"] for x in accounts if x["accountCode"] == "ACC-1")
    invested = client.post(
        f"{BASE}/accounts/{acc}/investments",
        json={"productId": pid, "startDate": "2026-10-01", "committedAmount": "5000"},
        headers=tokens["analyst"],
    )
    assert invested.status_code == 201, invested.text
    with patch("app.services.portfolio.today_ist", return_value=TODAY):
        got = client.get(
            f"{BASE}/products/{pid}/performance",
            params={"date": SECOND.isoformat()},
            headers=tokens["viewer"],
        )
    assert got.status_code == 200, got.text
    page = got.json()["data"]
    assert (page["accountCount"], page["aum"]) == (1, "2000.00")  # both lines of ACC-1
    [investor] = page["investors"]
    assert (investor["committed"], investor["crestFeePct"]) == ("5000.00", "3.6500")
    month_of = next(x for x in page["returns"] if x["period"] == "1M")
    assert month_of["value"] == "33.3333"  # 500 on 1,500

    # Once the investment ends, the account is no longer in the product, but its past still is.
    ended = client.put(
        f"{BASE}/investments/{invested.json()['data']['id']}",
        json={"endDate": "2026-12-01"}, headers=tokens["analyst"],
    )  # fmt: skip
    assert ended.status_code == 200, ended.text
    with patch("app.services.portfolio.today_ist", return_value=TODAY):
        later = client.get(f"{BASE}/products/{pid}/performance", headers=tokens["viewer"])
    after = later.json()["data"]
    assert (after["accountCount"], after["aum"], after["investors"]) == (0, "0.00", [])
    assert after["history"][-1]["date"] <= "2026-12-01"
    reopened = client.put(
        f"{BASE}/investments/{invested.json()['data']['id']}",
        json={"endDate": None}, headers=tokens["analyst"],
    )  # fmt: skip
    assert reopened.status_code == 200, reopened.text

    engine = create_async_engine(APP_URL)
    with patch("app.services.portfolio.today_ist", return_value=TODAY):
        await totals.recompute(session_factory(engine))
        dash = client.get(f"{BASE}/firm/dashboard", headers=tokens["viewer"])
        admin = client.get(f"{BASE}/firm/dashboard", headers=tokens["admin"])
    await engine.dispose()
    assert dash.status_code == 200, dash.text
    firm = dash.json()["data"]
    assert firm["returnsAsOf"] == TODAY.isoformat() and firm["returns"]
    assert "unverifiedInstruments" not in firm and "uploadsAwaitingReview" not in firm
    assert "unverifiedInstruments" in admin.json()["data"]
    assert any(x["productId"] == pid for x in firm["byProduct"])

    # NAV history: an Analyst enters it, and the same day again corrects it.
    navs = f"{BASE}/products/{pid}/navs"
    first = {"navDate": "2026-11-30", "nav": "12.5"}
    assert client.post(navs, json=first, headers=tokens["viewer"]).status_code == 403
    assert client.post(navs, json=first, headers=tokens["analyst"]).status_code == 201
    again = client.post(navs, json={**first, "nav": "12.75"}, headers=tokens["analyst"])
    assert again.status_code == 201, again.text
    future = {"navDate": "2999-01-01", "nav": "1"}
    assert client.post(navs, json=future, headers=tokens["analyst"]).status_code == 400
    zero = client.post(navs, json={**first, "nav": "0"}, headers=tokens["analyst"])
    assert zero.status_code != 201
    listed = client.get(navs, headers=tokens["viewer"]).json()["data"]
    assert listed == [{"navDate": "2026-11-30", "nav": "12.75", "source": "portal"}]


async def test_a_dollar_holding_also_has_its_return_in_dollars(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    us = f"Perf Dollar {tag} Inc"
    _instrument(client, tokens, name=us, assetClass="us_equity")
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    _fill(wb, "Holders", 2, {
        "Holder Code": "H-1", "Holder Name": "Dollar Holder", "Holder Type": "individual",
        "PAN": "ABCPE1235F",
    })  # fmt: skip
    _fill(wb, "Accounts", 2, {
        "Account Code": "ACC-1", "Holder Code": "H-1", "Account Type": "demat",
        "Provider": "Test Broker", "Currency": "USD", "Advised (Y/N)": "Y", "Status": "active",
    })  # fmt: skip
    # Up 20% in dollars while the dollar rose too.
    for row, (day, worth, rate) in enumerate([(FIRST, 100, 80), (SECOND, 120, 90)], start=2):
        _fill(wb, "Global & Offshore", row, {
            "Account Code": "ACC-1", "As-of Date": day, "Instrument Name": us,
            "Type": "US Stock", "Quantity / Shares": 10, "Invested (native)": 100,
            "Current Value (native)": worth, "Currency": "USD", "FX Rate to INR": rate,
            "Advised (Y/N)": "Y",
        })  # fmt: skip
    _, r = await _commit(client, tokens, factory, files, _bytes(wb))
    assert r.status_code == 200, r.text
    with (
        patch("app.services.holding_returns.today_ist", return_value=TODAY),
        patch("app.services.performance.today_ist", return_value=TODAY),
    ):
        got = client.get(
            f"{BASE}/clients/{cid}/performance",
            params={"date": SECOND.isoformat(), "level": "holding"},
            headers=tokens["viewer"],
        )
    assert got.status_code == 200, got.text
    [found] = got.json()["data"]["rows"]
    month = next(x for x in found["returns"] if x["period"] == "1M")
    native = next(x for x in found["nativeReturns"] if x["period"] == "1M")
    # 8,000 to 10,800 rupees; 100 to 120 dollars.
    assert (found["currency"], month["value"], native["value"]) == ("USD", "35.0000", "20.0000")
    assert native["benchmark"] is None
