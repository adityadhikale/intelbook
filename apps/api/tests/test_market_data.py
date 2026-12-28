# ruff: noqa: F811
"""Loading market data, its run records and Admin -> Market data (PLAN.md M12, §13).
Synthetic data only."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.services.marketdata import schedule, service
from app.services.marketdata.readers import MarketFileError
from app.services.portfolio import today_ist
from app.worker.handlers import build_handlers, upkeep
from tests.conftest import make_settings
from tests.test_market_readers import DAY, ONE, TWO, bhav
from tests.test_uploads import (  # noqa: F401  (fixtures and helpers)
    BASE,
    Tokens,
    client,
    factory,
    files,
    fresh_schema,
    owner,
    pytestmark,
    tokens,
    users,
)

RUNS = f"{BASE}/admin/market-data/runs"


async def _instrument(owner: asyncpg.Connection, name: str, **values: Any) -> uuid.UUID:
    row = {"name": name, "asset_class": "equity", "status": "active", **values}
    columns = ", ".join(row)
    marks = ", ".join(f"${n}" for n in range(1, len(row) + 1))
    key: uuid.UUID = await owner.fetchval(
        f"INSERT INTO ib_instruments ({columns}) VALUES ({marks}) RETURNING id",  # noqa: S608
        *row.values(),
    )
    return key


async def test_prices_are_loaded_once_and_replaced(factory: Any, owner: asyncpg.Connection) -> None:
    alpha = await _instrument(owner, "Alpha", isin=ONE)
    no_isin = await _instrument(owner, "Beta", nse_symbol="BETA")
    # The symbol is right but the ISIN differs: another security.
    other = await _instrument(owner, "Gamma", isin="INE000C01017", nse_symbol="GAMMA")
    dollars = await _instrument(owner, "Delta", isin="INE000D01015", currency="USD")
    rows = [
        ("1", ONE, "ALPHA", "EQ", "100.5", "1"), ("2", TWO, "BETA", "EQ", "20", "1"),
        ("3", "INE000Z01012", "GAMMA", "EQ", "30", "1"),
        ("4", "INE000D01015", "DELTA", "EQ", "40", "1"),
    ]  # fmt: skip
    data = bhav(*rows).encode()
    assert await service.load_file(factory, "nse", DAY, data) == (True, "Rows loaded: 2.")
    again = bhav(("1", ONE, "ALPHA", "EQ", "101", "1")).encode()
    assert await service.load_file(factory, "nse", DAY, again) == (True, "Rows loaded: 1.")
    assert (await service.load_file(factory, "bse", DAY, data))[0]
    sql = "SELECT close FROM ib_prices WHERE instrument_id = $1 AND source = $2"
    assert await owner.fetchval(sql, alpha, "nse") == Decimal(101)
    assert await owner.fetchval(sql, alpha, "bse") == Decimal("100.5")
    assert await owner.fetchval(sql, no_isin, "nse") == Decimal(20)
    for key in (other, dollars):
        assert await owner.fetchval(sql, key, "nse") is None


async def test_a_bad_file_changes_nothing_and_says_why(
    factory: Any, owner: asyncpg.Connection
) -> None:
    before = await owner.fetchval("SELECT count(*) FROM ib_prices")
    wrong_day = bhav(("1", ONE, "ALPHA", "EQ", "1", "1"), day="2026-12-23").encode()
    late = (today_ist() + timedelta(days=1)).isoformat()
    cases: list[tuple[str, date | None, bytes, str]] = [
        ("nse", DAY, wrong_day, "not the one of 2026-12-24"),
        ("nse", DAY, bhav().encode(), "holds no prices"),
        ("fbil", None, f"Date,Currency,Rate\n{late},USD,90\n".encode(), "in the future"),
        ("benchmarks", None, b"Date,Benchmark,Value\n2026-12-24,Nifty 9,5\n", "Not a benchmark"),
        ("holidays", None, b"Date,Description\n", "no rows"),
    ]
    for source, day, data, reason in cases:
        worked, message = await service.load_file(factory, source, day, data)
        assert not worked and reason in message
        run = await owner.fetchrow(
            "SELECT status, error, rows_loaded, finished_at FROM ib_market_data_runs "
            "ORDER BY started_at DESC LIMIT 1"
        )
        assert run is not None
        assert (run["status"], run["error"], run["rows_loaded"]) == ("failed", message, None)
        assert run["finished_at"] is not None
    assert await owner.fetchval("SELECT count(*) FROM ib_prices") == before


async def test_rates_benchmarks_and_holidays(factory: Any, owner: asyncpg.Connection) -> None:
    for source, data in (
        ("fbil", b"Date,Currency,Rate\n2026-12-24,USD,90.1234\n"),
        ("benchmarks", b"Date,Benchmark,Value\n2026-12-24,nifty 500 tri,40000\n"),
        ("holidays", b"Date,Description\n2026-12-25,Christmas\n"),
    ):
        assert await service.load_file(factory, source, None, data) == (True, "Rows loaded: 1.")
    assert await owner.fetchval("SELECT rate FROM ib_fx_rates") == Decimal("90.1234")
    assert await owner.fetchval("SELECT value FROM ib_benchmark_values") == Decimal(40000)
    assert await owner.fetchval("SELECT description FROM ib_market_holidays") == "Christmas"


async def test_admin_sees_the_state_and_asks_for_a_new_load(
    client: TestClient, tokens: Tokens, factory: Any, files: Any, owner: asyncpg.Connection,
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    body = {"source": "nse", "date": DAY.isoformat()}
    off = client.post(RUNS, json=body, headers=tokens["admin"])
    assert off.status_code == 409 and off.json()["errors"][0]["code"] == "DOWNLOADS_OFF"
    seen = client.get(RUNS, headers=tokens["analyst"]).json()["data"]
    assert seen["downloadsOn"] is False
    nse = next(s for s in seen["sources"] if s["source"] == "nse")
    assert nse["lastStatus"] == "failed" and nse["lastOkDate"] == DAY.isoformat()
    assert len(seen["sources"]) == 6 and seen["runs"][0]["rowsLoaded"] == 1

    app: Any = client.app
    monkeypatch.setattr(app.state.settings, "market_downloads", True)
    late = {"source": "nse", "date": (today_ist() + timedelta(days=1)).isoformat()}
    assert client.post(RUNS, json=late, headers=tokens["admin"]).status_code == 422
    old = {"source": "amfi", "date": "2026-01-01"}
    assert client.post(RUNS, json=old, headers=tokens["admin"]).status_code == 422
    assert client.post(RUNS, json=body, headers=tokens["admin"]).status_code == 202
    payload = await owner.fetchrow(
        "SELECT payload->>'source' AS source, payload->>'date' AS date, payload->>'by' AS by "
        "FROM ib_jobs WHERE job_type = 'load_market_data'"
    )
    assert payload is not None

    def refuses(source: str, day: date) -> bytes:
        raise MarketFileError("The website answered 403.")

    monkeypatch.setattr(service, "fetch", refuses)
    for downloads, reason in ((False, service.DOWNLOADS_OFF), (True, "The website answered 403.")):
        handler = build_handlers(make_settings(tmp_path, market_downloads=downloads))
        await handler["load_market_data"](factory, dict(payload))
        newest = "SELECT error FROM ib_market_data_runs ORDER BY started_at DESC LIMIT 1"
        assert await owner.fetchval(newest) == reason
    run = client.get(RUNS, headers=tokens["admin"]).json()["data"]["runs"][0]
    assert (run["status"], run["error"]) == ("failed", "The website answered 403.")
    mails = await owner.fetch(
        "SELECT payload->>'reason' AS reason FROM ib_jobs WHERE job_type = 'send_email' "
        "AND payload->>'notice' = 'market_data_failed'"
    )
    admins = await owner.fetchval(
        "SELECT count(*) FROM ib_users WHERE role = 'admin' AND is_active "
        "AND password_hash IS NOT NULL"
    )
    assert admins and len(mails) == 2 * admins  # both failures, to every Admin
    assert run["startedByName"] and run["forDate"] == DAY.isoformat()
    assert await owner.fetchval(
        "SELECT count(*) FROM ib_audit_log WHERE event_type = 'MARKET_DATA_RUN' AND entity_id = $1",
        uuid.UUID(run["id"]),
    ) == 1  # fmt: skip


async def test_held_instruments_without_a_recent_price(
    client: TestClient, tokens: Tokens, factory: Any, owner: asyncpg.Connection
) -> None:
    today = today_ist()
    client_id = await owner.fetchval(
        "INSERT INTO ib_clients (client_code, name, client_type, status) "
        "VALUES ('CCL-900001', 'Dummy', 'individual', 'active') RETURNING id"
    )
    holder = await owner.fetchval(
        "INSERT INTO ib_holders (client_id, holder_code, name, holder_type) "
        "VALUES ($1, 'H1', 'Dummy', 'individual') RETURNING id",
        client_id,
    )
    account = await owner.fetchval(
        "INSERT INTO ib_accounts (client_id, holder_id, account_code, account_type, provider, "
        "is_advised) "
        "VALUES ($1, $2, 'A1', 'demat', 'Broker', true) RETURNING id",
        client_id, holder,
    )  # fmt: skip
    by = await owner.fetchval("SELECT id FROM ib_users LIMIT 1")
    snapshot = await owner.fetchval(
        "INSERT INTO ib_snapshots (account_id, as_of_date, version_num, status, source, "
        "committed_by, committed_at) VALUES ($1, $2, 1, 'current', 'portal', $3, now()) "
        "RETURNING id",
        account, today - timedelta(days=3), by,
    )  # fmt: skip
    ids = {}
    for name, kind, price in (
        ("Never", "equity", None), ("Fresh", "equity", today), ("Old", "mutual_fund", 30),
        ("Unlisted", "unlisted_equity", None),
    ):  # fmt: skip
        ids[name] = await _instrument(owner, name, asset_class=kind)
        await owner.execute(
            "INSERT INTO ib_holding_lines (snapshot_id, instrument_id, source_sheet, "
            "quantity, currency, market_value_native, market_value_inr, is_advised) "
            "VALUES ($1, $2, 'Equity', 1, 'INR', 1, 1, true)",
            snapshot, ids[name],
        )  # fmt: skip
        if price is not None:
            day = price if isinstance(price, date) else today - timedelta(days=price)
            await owner.execute(
                "INSERT INTO ib_prices (instrument_id, price_date, source, close) "
                "VALUES ($1, $2, 'nse', 5)",
                ids[name], day,
            )  # fmt: skip
    # A fund value from AMFI does not make the price of a listed instrument new.
    await owner.execute(
        "INSERT INTO ib_prices (instrument_id, price_date, source, close) "
        "VALUES ($1, $2, 'amfi', 5)",
        ids["Never"], today,
    )  # fmt: skip
    stale = client.get(RUNS, headers=tokens["analyst"]).json()["data"]["stale"]
    assert [(s["name"], s["lastPriceDate"]) for s in stale] == [
        ("Never", None), ("Old", (today - timedelta(days=30)).isoformat()),
    ]  # fmt: skip
    # After a merge the surviving instrument counts, also for lines entered before it.
    await owner.execute(
        "UPDATE ib_instruments SET status = 'merged', merged_into_id = $2 WHERE id = $1",
        ids["Never"], ids["Fresh"],
    )  # fmt: skip
    stale = client.get(RUNS, headers=tokens["analyst"]).json()["data"]["stale"]
    assert [s["name"] for s in stale] == ["Old"]
    await owner.execute("UPDATE ib_accounts SET closed_on = $2, status = 'closed' WHERE id = $1",
                        account, today)  # fmt: skip
    assert client.get(RUNS, headers=tokens["analyst"]).json()["data"]["stale"] == []


async def test_a_run_that_was_cut_off_is_closed(factory: Any, owner: asyncpg.Connection) -> None:
    sql = (
        "INSERT INTO ib_market_data_runs (source, started_at) "
        "VALUES ('bse', now() - $1::interval) RETURNING id"
    )
    old = await owner.fetchval(sql, timedelta(hours=2))
    recent = await owner.fetchval(sql, timedelta(minutes=5))
    await service.close_cut_off(factory)
    found = "SELECT status FROM ib_market_data_runs WHERE id = $1"
    assert await owner.fetchval(found, old) == "failed"
    assert await owner.fetchval(found, recent) == "running"


async def test_the_schedule_queues_each_time_once(
    factory: Any, owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    today = today_ist()
    monday, tuesday = today - timedelta(days=2), today - timedelta(days=1)
    loads = [schedule.Load("nse", monday, 1, False), schedule.Load("nse", tuesday, 1, False),
             schedule.Load("amfi", tuesday, 1, False)]  # fmt: skip
    monkeypatch.setattr(schedule, "due", lambda *_: loads)
    for source in ("nse", "amfi"):  # loaded already, by hand or by an earlier time
        await owner.execute(
            "INSERT INTO ib_market_data_runs (source, for_date, status) VALUES ($1, $2, 'ok')",
            source, monday if source == "nse" else tuesday,
        )  # fmt: skip
    keys = "SELECT payload->>'key' FROM ib_jobs WHERE payload ? 'key' ORDER BY 1"
    await upkeep(factory)
    assert await owner.fetch(keys) == []  # downloads are off
    await upkeep(factory, downloads=True)
    assert await schedule.queue_due(factory) == 0
    # AMFI is always loaded again in the morning, NSE only while the day is missing.
    assert [r[0] for r in await owner.fetch(keys)] == [f"amfi:{tuesday}:1", f"nse:{tuesday}:1"]
    loads[1] = schedule.Load("nse", tuesday, 3, True)
    assert await schedule.queue_due(factory) == 1

    def refuses(source: str, day: date) -> bytes:
        raise MarketFileError("The website answered 403.")

    monkeypatch.setattr(service, "fetch", refuses)
    handler = build_handlers(make_settings(tmp_path, market_downloads=True))["load_market_data"]
    mails = "SELECT count(*) FROM ib_jobs WHERE payload->>'notice' = 'market_data_failed'"
    before = await owner.fetchval(mails)
    payload = {"source": "nse", "date": tuesday.isoformat(), "key": f"nse:{tuesday}:3"}
    await handler(factory, {**payload, "tell": False})
    assert await owner.fetchval(mails) == before  # there is another time today
    await handler(factory, {**payload, "tell": True})
    assert await owner.fetchval(mails) > before

    # What waited in the queue is looked at again when its turn comes.
    count = "SELECT count(*) FROM ib_market_data_runs"
    runs = await owner.fetchval(count)
    off = build_handlers(make_settings(tmp_path, market_downloads=False))["load_market_data"]
    await off(factory, {**payload, "tell": True})
    old = {"source": "amfi", "date": monday.isoformat(), "key": f"amfi:{monday}:1"}
    await handler(factory, old)
    await handler(factory, {"source": "nse", "date": monday.isoformat(), "key": "loaded"})
    assert await owner.fetchval(count) == runs
    assert await schedule.queue_due(factory) == 1  # the time that was skipped comes back


async def test_catching_up_sends_one_email_per_source(
    factory: Any, owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    today = today_ist()
    days = [today - timedelta(days=n) for n in (40, 39, 38)]  # no other test loads these
    loads = [schedule.Load("bse", d, 3, d != days[-1]) for d in days]
    monkeypatch.setattr(schedule, "due", lambda *_: loads)
    assert await schedule.queue_due(factory) == 3
    tell = (
        "SELECT payload->>'date' FROM ib_jobs WHERE payload->>'key' LIKE 'bse:%' "
        "AND payload->>'tell' = 'true'"
    )
    assert len(await owner.fetch(tell)) == 2

    def refuses(source: str, day: date) -> bytes:
        raise MarketFileError("The website answered 403.")

    monkeypatch.setattr(service, "fetch", refuses)
    handler = build_handlers(make_settings(tmp_path, market_downloads=True))["load_market_data"]
    for d in days[:2]:
        await handler(factory, {"source": "bse", "date": d.isoformat(), "key": "k", "tell": True})
    told = await owner.fetch(
        "SELECT DISTINCT payload->>'date' FROM ib_jobs "
        "WHERE payload->>'notice' = 'market_data_failed' AND payload->>'source' = 'bse'"
    )
    assert [r[0] for r in told] == [days[0].isoformat()]


async def test_a_load_whose_job_died_is_reported_once(
    factory: Any, owner: asyncpg.Connection
) -> None:
    mails = "SELECT count(*) FROM ib_jobs WHERE payload->>'notice' = 'market_data_failed'"
    before = await owner.fetchval(mails)
    # An earlier test has told about nse already; a day long ago does not count as told.
    await owner.execute("UPDATE ib_jobs SET created_at = now() - interval '4 hours'")
    for day, tell in (("2026-10-01", "true"), ("2026-10-02", "false"), ("2026-12-24", "true")):
        await owner.execute(
            "INSERT INTO ib_jobs (id, job_type, status, payload) VALUES (gen_random_uuid(), "
            "'load_market_data', 'failed', $1::jsonb)",
            f'{{"source": "nse", "date": "{day}", "tell": {tell}}}',
        )
    await upkeep(factory)
    after = await owner.fetchval(mails)
    assert after > before
    told = "SELECT DISTINCT payload->>'date' FROM ib_jobs WHERE payload->>'reason' = $1"
    # Not for 24 December: an earlier test loaded it.
    assert [r[0] for r in await owner.fetch(told, service.CUT_OFF)] == ["2026-10-01"]
    assert await service.tell_lost(factory) == 0
    assert await owner.fetchval(mails) == after


async def test_the_benchmark_list_is_there(owner: asyncpg.Connection) -> None:
    names = [r["name"] for r in await owner.fetch("SELECT name FROM ib_benchmarks")]
    assert len(names) == 7 and "Nifty 500 TRI" in names
