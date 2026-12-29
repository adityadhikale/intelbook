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

from app.analytics.daily import Calendar, DailyLine, Span
from app.analytics.daily import daily_values as daily
from app.models.market import Price
from app.services import daily_values, jobs
from app.services.marketdata import schedule, service
from app.services.marketdata.readers import MarketFileError
from app.services.portfolio import today_ist
from app.services.prices import closes_for, mark_falls, prices_for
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


async def _daily(owner: asyncpg.Connection, account: Any) -> dict[date, tuple[int, int]]:
    rows = await owner.fetch(
        "SELECT val_date, market_value_inr AS value, net_flow_inr AS flow "
        "FROM ib_valuation_daily WHERE account_id = $1",
        account,
    )
    return {r["val_date"]: (int(r["value"]), int(r["flow"])) for r in rows}


async def test_daily_values_are_kept_current(factory: Any, owner: asyncpg.Connection) -> None:
    today = today_ist()

    def ago(n: int) -> date:
        return today - timedelta(days=n)

    client_id = await owner.fetchval(
        "INSERT INTO ib_clients (client_code, name, client_type, status) "
        "VALUES ('CCL-900077', 'Daily', 'individual', 'active') RETURNING id"
    )
    holder = await owner.fetchval(
        "INSERT INTO ib_holders (client_id, holder_code, name, holder_type) "
        "VALUES ($1, 'H1', 'Daily', 'individual') RETURNING id", client_id,
    )  # fmt: skip
    account = await owner.fetchval(
        "INSERT INTO ib_accounts (client_id, holder_id, account_code, account_type, provider, "
        "is_advised) VALUES ($1, $2, 'A1', 'demat', 'Broker', true) RETURNING id",
        client_id, holder,
    )  # fmt: skip
    share = await _instrument(owner, "Daily Share", isin="INE009A01021")
    by = await owner.fetchval("SELECT id FROM ib_users LIMIT 1")
    for days, quantity in ((40, 10), (20, 20)):
        snapshot = await owner.fetchval(
            "INSERT INTO ib_snapshots (account_id, as_of_date, version_num, status, source, "
            "committed_by, committed_at) VALUES ($1, $2, 1, 'current', 'portal', $3, now()) "
            "RETURNING id", account, ago(days), by,
        )  # fmt: skip
        await owner.execute(
            "INSERT INTO ib_holding_lines (snapshot_id, instrument_id, source_sheet, quantity, "
            "currency, market_value_native, market_value_inr, is_advised) "
            "VALUES ($1, $2, 'Equity', $3, 'INR', $4, $4, true)",
            snapshot, share, quantity, quantity * 100,
        )  # fmt: skip
    for kind, amount in (("deposit", 500), ("withdrawal", 200)):
        await owner.execute(
            "INSERT INTO ib_cash_flows (account_id, flow_date, flow_type, amount, amount_inr, "
            "is_external, source) VALUES ($1, $2, $3, $4, $4, true, 'template')",
            account, ago(5), kind, amount,
        )  # fmt: skip
    await daily_values.recompute(factory, client_id)
    rows = await _daily(owner, account)
    assert len(rows) == 41 and min(rows) == ago(40) and max(rows) == today
    assert (rows[ago(21)], rows[ago(20)]) == ((1000, 0), (2000, 0))
    assert rows[ago(5)] == (2000, 300)

    # A price is loaded: each client with holdings is worked out again from that day on, once.
    await owner.execute("DELETE FROM ib_jobs")
    day = ago(3)
    while day.weekday() > 4:
        day -= timedelta(days=1)
    await owner.execute(
        "INSERT INTO ib_prices (instrument_id, price_date, source, close) VALUES ($1, $2, "
        "'nse', 90)",
        share, day,
    )  # fmt: skip

    async def queue(since: date) -> int:
        async with factory() as db:
            added = await daily_values.queue_all(db, since)
            await db.commit()
            return added

    clients = await queue(day)
    assert clients >= 1 and await queue(day) == 0
    assert await queue(day - timedelta(days=1)) == clients  # an earlier day is not covered
    payload = {"client_id": str(client_id), "since": day.isoformat()}
    await daily_values.run_job(factory, payload)
    rows = await _daily(owner, account)
    assert rows[day - timedelta(days=1)][0] == 2000 and rows[day][0] == rows[today][0] == 1800

    # Anything else in the queue goes first.
    async with factory() as db:
        await jobs.enqueue(db, "send_email", {})
        claimed = await jobs.claim_next(db, "test")
    assert claimed is not None and claimed.job_type == "send_email"
    await owner.execute("DELETE FROM ib_jobs")

    # A closed account ends with nothing on its closing day; a deleted client has no rows.
    await owner.execute(
        "UPDATE ib_accounts SET closed_on = $2, status = 'closed' WHERE id = $1", account, ago(10)
    )
    await daily_values.recompute(factory, client_id)
    rows = await _daily(owner, account)
    assert max(rows) == ago(10) and rows[ago(10)] == (0, 0) and rows[ago(11)][0] == 2000
    await owner.execute("UPDATE ib_clients SET is_deleted = true WHERE id = $1", client_id)
    await daily_values.recompute(factory, client_id)
    assert await _daily(owner, account) == {}


async def test_only_changed_prices_are_worked_out_again(
    factory: Any, owner: asyncpg.Connection
) -> None:
    client_id = await owner.fetchval(
        "INSERT INTO ib_clients (client_code, name, client_type, status) "
        "VALUES ('CCL-900078', 'Merged', 'individual', 'active') RETURNING id"
    )
    holder = await owner.fetchval(
        "INSERT INTO ib_holders (client_id, holder_code, name, holder_type) "
        "VALUES ($1, 'H1', 'Merged', 'individual') RETURNING id", client_id,
    )  # fmt: skip
    account = await owner.fetchval(
        "INSERT INTO ib_accounts (client_id, holder_id, account_code, account_type, provider, "
        "is_advised) VALUES ($1, $2, 'A1', 'demat', 'Broker', true) RETURNING id",
        client_id, holder,
    )  # fmt: skip
    snapshot = await owner.fetchval(
        "INSERT INTO ib_snapshots (account_id, as_of_date, version_num, status, source, "
        "committed_at) VALUES ($1, '2025-02-03', 1, 'current', 'portal', now()) RETURNING id",
        account,
    )
    last = await _instrument(owner, "Third Name", isin="INE030A01027")
    second = await _instrument(owner, "Second Name", status="merged", merged_into_id=last)
    oldest = await _instrument(owner, "First Name", status="merged", merged_into_id=second)
    await owner.execute(
        "INSERT INTO ib_holding_lines (snapshot_id, instrument_id, source_sheet, quantity, "
        "currency, market_value_native, market_value_inr, is_advised) "
        "VALUES ($1, $2, 'Equity', 10, 'INR', 1000, 1000, true)", snapshot, oldest,
    )  # fmt: skip
    waiting = (
        "SELECT payload->>'since' FROM ib_jobs WHERE job_type = 'recompute_client' "
        "AND payload->>'client_id' = $1"
    )
    day = date(2025, 2, 4)

    async def load(close: str) -> list[Any]:
        await owner.execute("DELETE FROM ib_jobs")
        row = ("1", "INE030A01027", "THIRD", "EQ", close, "1")
        data = bhav(row, day=day.isoformat()).encode()
        assert (await service.load_file(factory, "nse", day, data))[0]
        return [r[0] for r in await owner.fetch(waiting, str(client_id))]

    assert await load("100") == ["2025-02-04"]
    assert await load("100") == []  # nothing new
    assert await load("99") == ["2025-02-04"]
    # An edit of the last name reaches a line entered under the first.
    await owner.execute("DELETE FROM ib_jobs")
    async with factory() as db:
        await daily_values.queue_holders_of(db, [last])
        await db.commit()
    assert [r[0] for r in await owner.fetch(waiting, str(client_id))] == [None]


async def test_a_split_shows_when_the_exchange_changes(
    factory: Any, owner: asyncpg.Connection
) -> None:
    """NSE is missing on the day before the split: its fall is from before the holdings."""
    share = await _instrument(owner, "Split Share", isin="INE081A01020")
    for source, day, close, fell in (
        ("nse", 2, 100, None), ("bse", 3, 100, None), ("nse", 4, 50, 2), ("bse", 4, 50, 3),
    ):  # fmt: skip
        await owner.execute(
            "INSERT INTO ib_prices (instrument_id, price_date, source, close, fell_from) "
            "VALUES ($1, $2, $3, $4, $5)",
            share, date(2025, 4, day), source, close, fell and date(2025, 4, fell),
        )  # fmt: skip
    since, until = date(2025, 4, 3), date(2025, 4, 4)
    async with factory() as db:
        found = await prices_for(db, [(share, since)], until)
        page = found.mark((share, since), "Equity", "INR", Decimal(10), Decimal(1000))
        closes = await closes_for(db, {share}, since, until, {})
    assert page.check and page.value == 1000
    held = DailyLine(share, "INR", Decimal(10), Decimal(1000), None, True, True)
    rows = daily([Span(since, until, [held])], closes, since, Calendar(frozenset(), 5))
    assert [r.value for r in rows] == [1000, 1000]


async def test_falls_are_marked_when_prices_arrive_late(
    factory: Any, owner: asyncpg.Connection
) -> None:
    share = await _instrument(owner, "Late Share", isin="INE062A01020")

    async def load(day: int, close: int) -> dict[int, int | None]:
        async with factory() as db:
            await service._upsert(db, Price, [{
                "instrument_id": share, "price_date": date(2025, 3, day), "source": "nse",
                "close": close,
            }])  # fmt: skip
            await mark_falls(db, "nse", [(share, date(2025, 3, day))])
            await db.commit()
        rows = await owner.fetch(
            "SELECT price_date, fell_from FROM ib_prices WHERE instrument_id = $1", share
        )
        return {r["price_date"].day: r["fell_from"] and r["fell_from"].day for r in rows}

    assert await load(3, 100) == {3: None}
    assert await load(5, 60) == {3: None, 5: 3}
    # The day between arrives later: the fall was from that day.
    assert await load(4, 90) == {3: None, 4: None, 5: 4}
    assert await load(4, 70) == {3: None, 4: 3, 5: None}
    assert await load(4, 80) == {3: None, 4: None, 5: 4}  # exactly 20% is no fall
