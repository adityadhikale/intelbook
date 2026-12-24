"""Speed measurements against PLAN.md §25.1, on made-up data at the Phase 1 size of §25.3
(50 clients, 750 accounts, 50,000 holding lines). Run by hand, not in CI:

    uv run python -m tests.perf

The page load in a browser is measured by apps/web/e2e/perf.spec.ts on the same data.

It REBUILDS the test database (IB_TEST_DATABASE_*, always named ib_test), as the tests do.
The API runs in this process with the pool of one Render web worker (3 + 2 connections). For
each step it prints the time, the target and the number of database statements: production has
the API in Singapore and the database in Mumbai, so each statement costs more there.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
import statistics
import sys
import tempfile
import time
import uuid
from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

import asyncpg
import httpx2
from openpyxl import load_workbook
from sqlalchemy import event

from app.core.config import Settings
from app.db.bootstrap import connect, params_from_url
from app.services import reports
from app.services.instruments import normalise_name
from app.services.portfolio import today_ist
from app.services.upload_processing import process_upload
from app.storage.file_store import LocalFileStore
from main import create_app
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema
from tests.test_auth_flow import PASSWORD, _seed
from tests.test_template_validate import loader
from tests.test_uploads import _valid_isin

BASE = "/api/v1/intelbook"
CLIENTS, ACCOUNTS_EACH, INSTRUMENTS, SEEDED_LINES = 50, 15, 8000, 63
USERS, USER_SECONDS = 20, 30
WORDS = [
    "Aarav",
    "Bharat",
    "Chandra",
    "Deccan",
    "Eastern",
    "Falcon",
    "Ganga",
    "Himalaya",
    "Indus",
    "Jupiter",
    "Konkan",
    "Lotus",
    "Malabar",
    "Narmada",
    "Orient",
    "Pioneer",
    "Quartz",
    "Royal",
    "Sahyadri",
    "Tungsten",
    "Unity",
    "Vindhya",
    "Western",
    "Yamuna",
]
TRADES = [
    "Cement",
    "Chemicals",
    "Foods",
    "Finance",
    "Motors",
    "Pharma",
    "Power",
    "Steel",
    "Systems",
    "Textiles",
]

rng = random.Random(8)  # noqa: S311 - the same made-up data every time


@dataclass
class Meter:
    """Counts database statements, and prints the result lines."""

    statements: int = 0
    kinds: Counter[str] = field(default_factory=Counter)  # by how the statement begins
    failed: bool = False

    def add(self, what: str, seconds: float, target: float | None, statements: int) -> None:
        verdict = "" if target is None else ("ok" if seconds < target else "MISSED")
        self.failed |= verdict == "MISSED"
        wanted = "" if target is None else f"< {target:g} s"
        line = f"{what:<52}{seconds:>8.2f} s  {wanted:>9}  {verdict:<7}{statements:>6} statements"
        print(line, flush=True)
        # Something asked for again and again is what a far-away database makes slow.
        for kind, times in self.kinds.most_common(4):
            if times >= 50:
                print(f"    {times:>6} x {kind}", flush=True)
        self.kinds.clear()


meter = Meter()


@asynccontextmanager
async def timed(what: str, target: float | None = None) -> AsyncIterator[None]:
    before, start = meter.statements, time.perf_counter()
    meter.kinds.clear()
    yield
    meter.add(what, time.perf_counter() - start, target, meter.statements - before)


@dataclass(frozen=True)
class Stock:
    id: uuid.UUID
    name: str
    isin: str


def _stocks() -> list[Stock]:
    names = [
        f"{a} {b} {c}{d}"
        for a in WORDS
        for b in WORDS
        for c in TRADES
        for d in ("", " India")
        if a != b
    ]
    rng.shuffle(names)
    return [
        Stock(
            uuid.UUID(int=rng.getrandbits(128), version=4), f"{name} Ltd", _valid_isin(f"{n:08d}")
        )
        for n, name in enumerate(names[:INSTRUMENTS])
    ]


async def fill(owner: asyncpg.Connection, stocks: list[Stock]) -> list[tuple[uuid.UUID, str]]:
    """The made-up book. The first three clients have accounts but no holdings: the uploads
    bring those. Returns the clients as (id, code)."""
    await owner.copy_records_to_table(
        "ib_instruments",
        # Every second one has no sector, so an upload that gives it has to store it.
        records=[
            (s.id, s.name, s.isin, "equity", "active", None if n % 2 else "Industrials")
            for n, s in enumerate(stocks)
        ],
        columns=["id", "name", "isin", "asset_class", "status", "sector"],
    )
    await owner.copy_records_to_table(
        "ib_instrument_aliases",
        records=[(uuid.uuid4(), s.id, normalise_name(s.name), "name") for s in stocks],
        columns=["id", "instrument_id", "alias_normalised", "alias_type"],
    )
    clients, lines_of, holders, accounts, snapshots, lines = [], [], [], [], [], []
    today = today_ist()
    for c in range(CLIENTS):
        cid, code = uuid.uuid4(), f"CCL-9{c:05d}"
        clients.append((cid, code, f"Speed Family {c:02d}", "family", "active"))
        lines_of.append((uuid.uuid4(), cid, "pms", "individual"))
        own = [uuid.uuid4() for _ in range(3)]
        holders += [(h, cid, f"H-{n}", f"Holder {n}", "individual") for n, h in enumerate(own)]
        for a in range(ACCOUNTS_EACH):
            aid = uuid.uuid4()
            accounts.append(
                (aid, cid, own[a % 3], f"ACC-{a:02d}", "demat", "Test Broker", True, "Core")
            )
            if c < 3:
                continue
            sid, value = uuid.uuid4(), SEEDED_LINES * 1200
            snapshots.append(
                (sid, aid, today - timedelta(days=30), 1, "current", "template",
                 SEEDED_LINES * 1000, value, SEEDED_LINES, datetime.now(UTC))
            )  # fmt: skip
            for row, s in enumerate(rng.sample(stocks, SEEDED_LINES), 2):
                lines.append(
                    (uuid.uuid4(), sid, s.id, s.name, "Equity", row, 10, "INR", 1000, 1200,
                     1000, 1200, 200, True)
                )  # fmt: skip
    for table, records, columns in (
        ("ib_clients", clients, "id client_code name client_type status"),
        ("ib_client_business_lines", lines_of, "id client_id business_line category"),
        ("ib_holders", holders, "id client_id holder_code name holder_type"),
        ("ib_accounts", accounts,
         "id client_id holder_id account_code account_type provider is_advised sleeve"),
        ("ib_snapshots", snapshots,
         "id account_id as_of_date version_num status source invested_inr market_value_inr "
         "line_count committed_at"),
        ("ib_holding_lines", lines,
         "id snapshot_id instrument_id raw_name source_sheet source_row quantity currency "
         "invested_native market_value_native invested_inr market_value_inr unrealised_pnl_inr "
         "is_advised"),
    ):  # fmt: skip
        await owner.copy_records_to_table(table, records=records, columns=columns.split())
    await owner.execute("ANALYZE")
    print(f"Seeded {len(clients)} clients, {len(accounts)} accounts, {len(lines):,} lines")
    return [(c[0], c[1]) for c in clients]


def filled(blank: bytes, stocks: list[Stock], rows: int, as_of: date, *, spelt: bool) -> bytes:
    """`rows` equity lines spread over the client's accounts. One in twenty has no ISIN but
    the exact name. With spelt=False no line has an ISIN and every name is misspelt, the worst case
    for the matcher."""
    wb = load_workbook(BytesIO(blank))
    ws = wb["Equity"]
    at = {str(c.value): c.column for c in ws[1] if c.value}
    per = -(-rows // ACCOUNTS_EACH)
    # Mostly different holdings in each account, and one in twenty held in two of them: more
    # than 1,000 warnings in one file would stop it from being committed (E-299).
    pool = rng.sample(stocks, per * ACCOUNTS_EACH)
    step = per - per // 20
    picks = [(a, s) for a in range(ACCOUNTS_EACH) for s in pool[a * step : a * step + per]][:rows]
    for n, (a, s) in enumerate(picks):
        cost = rng.randint(1, 500) * 1000
        values: dict[str, Any] = {
            "Account Code": f"ACC-{a:02d}",
            "As-of Date": as_of,
            "Instrument Name": s.name if spelt else s.name.replace("a", "aa", 1) + " Co",
            "ISIN": s.isin if spelt and n % 20 else None,
            "Sector": "Materials",
            "Listed (Y/N)": "Y",
            "Quantity": 100,
            "Invested (₹)": cost,
            "Current Value (₹)": round(cost * 1.1),
        }
        for header, value in values.items():
            ws.cell(n + 2, at[header]).value = value
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def moved(data: bytes, as_of: date) -> bytes:
    """Next month's file: the pre-filled download with a new date and other values."""
    wb = load_workbook(BytesIO(data))
    ws = wb["Equity"]
    at = {str(c.value): c.column for c in ws[1] if c.value}
    for row in range(2, ws.max_row + 1):
        if ws.cell(row, at["Account Code"]).value:
            ws.cell(row, at["As-of Date"]).value = as_of
            cell = ws.cell(row, at["Current Value (₹)"])
            cell.value = round(float(str(cell.value)) * 1.03, 2)
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


class Run:
    def __init__(self, app: Any, http: httpx2.AsyncClient, files: Path) -> None:
        self.app, self.http, self.store = app, http, LocalFileStore(files, "x" * 32)
        self.factory = app.state.session_factory

    async def call(self, method: str, path: str, **kwargs: Any) -> httpx2.Response:
        r = await self.http.request(method, BASE + path, **kwargs)
        if r.status_code >= 400:
            sys.exit(f"{method} {path} answered {r.status_code}: {r.text[:400]}")
        return r

    async def upload(self, label: str, data: bytes, review: float, commit: float | None) -> None:
        r = await self.call(
            "POST", "/uploads", params={"filename": f"{uuid.uuid4().hex}.xlsx"}, content=data
        )
        uid = r.json()["data"]["id"]
        async with timed(f"{label}: to the review screen", review):
            await process_upload(self.factory, self.store, loader, uuid.UUID(uid))
        async with timed(f"{label}: review screen data", 0.5):
            await self.call("GET", f"/uploads/{uid}/review")
        got = (await self.call("GET", f"/uploads/{uid}")).json()["data"]
        if got["status"] != "review_required":
            sys.exit(f"{label}: {got['status']} {got['failureDetail']}")
        if commit is None:
            return
        issues = (await self.call("GET", f"/uploads/{uid}/issues")).json()["data"]
        if errors := [i["message"] for i in issues if i["level"] in ("error", "decision")]:
            sys.exit(f"{label}: the made-up file has {len(errors)} errors: {errors[:4]}")
        for code in sorted({i["code"] for i in issues if i["level"] == "warning"} - {"W-002"}):
            await self.call("POST", f"/uploads/{uid}/issues/acknowledge", json={"code": code})
        async with timed(f"{label}: commit", commit):
            await self.call("POST", f"/uploads/{uid}/commit")

    async def page(self, what: str, path: str, times: int = 12) -> None:
        """The 95th percentile of `times` reads, one after another (the first is a warm-up)."""
        await self.call("GET", path)
        before, taken = meter.statements, []
        for _ in range(times):
            start = time.perf_counter()
            await self.call("GET", path)
            taken.append(time.perf_counter() - start)
        meter.add(what, p95(taken), 0.5, (meter.statements - before) // times)

    async def crowd(self, paths: list[str]) -> None:
        """USERS people reading pages at once, each pausing about a second between pages."""
        taken: list[float] = []
        end = time.perf_counter() + USER_SECONDS

        async def person() -> None:
            await asyncio.sleep(rng.random())
            while time.perf_counter() < end:
                start = time.perf_counter()
                await self.call("GET", rng.choice(paths))
                taken.append(time.perf_counter() - start)
                await asyncio.sleep(0.5 + rng.random())

        before = meter.statements
        await asyncio.gather(*(person() for _ in range(USERS)))
        each = (meter.statements - before) // max(len(taken), 1)
        meter.add(
            f"{USERS} users, {len(taken)} pages: middle", statistics.median(taken), None, each
        )
        meter.add(f"{USERS} users, {len(taken)} pages: 95%", p95(taken), 0.5, each)


def p95(taken: list[float]) -> float:
    return sorted(taken)[max(0, -(-len(taken) * 95 // 100) - 1)]


async def measure(run: Run, stocks: list[Stock], clients: list[tuple[uuid.UUID, str]]) -> None:
    big, mid, odd = (str(c[0]) for c in clients[:3])
    seeded = str(clients[5][0])
    today = today_ist()
    first, second = today - timedelta(days=30), today - timedelta(days=1)

    async def blank(cid: str) -> bytes:
        r = await run.call("GET", f"/clients/{cid}/template", params={"mode": "current"})
        return r.content

    await run.upload(
        "1,000 rows, first upload",
        filled(await blank(mid), stocks, 1000, first, spelt=True),
        30,
        10,
    )
    await run.upload(
        "5,000 rows, first upload",
        filled(await blank(big), stocks, 5000, first, spelt=True),
        120,
        10,
    )
    async with timed("Template download, about 1,000 holdings", 5):
        await blank(seeded)
    async with timed("Template download, 5,000 holdings", None):
        data = await blank(big)
    await run.upload("5,000 rows, next month", moved(data, second), 120, 10)
    await run.upload(
        "5,000 misspelt rows, no ISIN",
        filled(await blank(odd), stocks, 5000, first, spelt=False),
        120,
        None,
    )

    snapshot = await _one_snapshot(run, seeded)
    pages = [
        "/clients",
        f"/clients/{seeded}",
        f"/clients/{seeded}/valuation",
        f"/clients/{seeded}/consolidated",
        f"/snapshots/{snapshot}",
    ]
    for what, path in zip(
        ("Client list", "Client", "Overview totals", "Consolidated holdings", "Snapshot"),
        pages, strict=True,
    ):  # fmt: skip
        await run.page(f"{what}: 95%", path)
    await run.page("Overview totals, 5,000 holdings: 95%", f"/clients/{big}/valuation")
    await run.page("Consolidated, 5,000 holdings: 95%", f"/clients/{big}/consolidated")
    await run.crowd(pages)

    for label, cid in (("about 1,000 holdings", seeded), ("5,000 holdings", big)):
        r = await run.call("POST", f"/clients/{cid}/reports", json={"formats": ["pdf"]})
        rid = r.json()["data"][0]["id"]
        async with timed(f"PDF report, {label}", 20):
            await reports.generate(run.factory, run.store, uuid.UUID(rid))
        done = (await run.call("GET", f"/reports/{rid}")).json()["data"]
        if done["status"] != "ready":
            sys.exit(f"The report ended {done['status']}: {done['failureDetail']}")


async def _one_snapshot(run: Run, cid: str) -> str:
    accounts = (await run.call("GET", f"/clients/{cid}/accounts")).json()["data"]
    found = (await run.call("GET", f"/accounts/{accounts[0]['id']}/snapshots")).json()["data"]
    return str(found[0]["id"])


async def fill_test_database() -> tuple[list[Stock], list[tuple[uuid.UUID, str]]]:
    assert OWNER_URL
    stocks = _stocks()
    owner = await connect(params_from_url(OWNER_URL))
    try:
        if await owner.fetchval("SELECT current_database()") != "ib_test":
            sys.exit("IB_TEST_DATABASE_MIGRATION_URL must point at ib_test")
        return stocks, await fill(owner, stocks)
    finally:
        await owner.close()


async def main_async() -> None:
    stocks, clients = await fill_test_database()
    with tempfile.TemporaryDirectory() as folder:
        settings = Settings(
            _env_file=None, environment="test", database_url=APP_URL, db_pool_size=3,
            db_max_overflow=2, local_file_root=Path(folder), log_level="ERROR",
        )  # fmt: skip
        app = create_app(settings)
        for limiter in app.state.rate_limits.values():
            limiter.limit = 1_000_000
        user = await _seed("analyst")
        async with (
            app.router.lifespan_context(app),
            httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app), base_url="https://testserver", timeout=600
            ) as http,
        ):

            @event.listens_for(app.state.engine.sync_engine, "before_cursor_execute")
            def _count(_c: Any, _u: Any, statement: str, *_: Any) -> None:
                meter.statements += 1
                meter.kinds[" ".join(statement.split())[:90]] += 1

            r = await http.post(
                f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD}
            )
            http.headers["Authorization"] = f"Bearer {r.json()['data']['accessToken']}"
            await measure(Run(app, http, Path(folder)), stocks, clients)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.parse_args()
    if not (APP_URL and OWNER_URL):
        sys.exit("Set IB_TEST_DATABASE_URL and IB_TEST_DATABASE_MIGRATION_URL")
    logging.disable(logging.WARNING)
    rebuild_schema()
    asyncio.run(main_async())
    return 1 if meter.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
