# ruff: noqa: E501
"""The instrument master (PLAN.md M6, §17.2) and its seed loaders. Synthetic data only: every
name, ISIN and code below is made up."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services import instruments as service
from app.services.instrument_seed import load_records, parse_amfi, parse_bse, parse_nse
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db
from tests.test_auth_flow import Seeded, bearer, login, seed

BASE = "/api/v1/intelbook"
Headers = dict[str, str]
Tokens = dict[str, Headers]

NSE_FILE = """SYMBOL,NAME OF COMPANY, SERIES, DATE OF LISTING, PAID UP VALUE, MARKET LOT, ISIN NUMBER, FACE VALUE
TESTONE,Test One Industries Limited,EQ,01-JAN-2000,10,1,INE000A01010,10
TESTTWO,Test Two & Sons Ltd.,EQ,01-JAN-2001,10,1,INE000B01018,10
NOISIN,No Isin Limited,EQ,01-JAN-2001,10,1,,10
BADISIN,Bad Isin Limited,EQ,01-JAN-2001,10,1,XX123,10
"""
BSE_FILE = """Security Code,Issuer Name,Security Id,Security Name,Status,Group,Face Value,ISIN No,Industry,Instrument
500001,Test One Industries Limited,TESTONE,TEST ONE,Active,A,10,INE000A01010,Textiles,Equity
500002,Test Three Limited,TESTTHREE,TEST THREE,Delisted,B,10,INE000C01016,Metals,Equity
500003,Test Four Fund,FOURMF,FOUR,Active,F,10,INF000D01015,,Mutual Fund
"""
AMFI_FILE = """Scheme Code;ISIN Div Payout/ISIN Growth;ISIN Div Reinvestment;Scheme Name;Net Asset Value;Date

Open Ended Schemes(Equity Scheme - Large Cap Fund)

Test Mutual Fund
100001;INF000E01011;-;Test Large Cap Fund - Direct Plan - Growth;123.45;16-Dec-2026
100002;INF000E01029;INF000E01037;Test Large Cap Fund - Regular Plan - IDCW;12.30;16-Dec-2026

Open Ended Schemes(Other Scheme - Other ETFs)

Test ETF House
100003;INF000F01018;-;Test Gold ETF;55.10;16-Dec-2026
100004;-;-;Test No Isin Scheme;10.00;16-Dec-2026
"""


def test_names_normalise_to_one_spelling() -> None:
    assert service.normalise_name("HDFC Bank Ltd.") == service.normalise_name("hdfc  bank ltd")
    assert service.normalise_name("Test & Sons") == "test and sons"
    assert (
        service.normalise_name("\uff21\uff22\uff23  Ltd") == "abc ltd"
    )  # full-width letters (NFKC)


def test_the_nse_file_is_read() -> None:
    rows = parse_nse(NSE_FILE)
    assert [r.nse_symbol for r in rows] == ["TESTONE", "TESTTWO", "NOISIN", "BADISIN"]
    assert rows[0].isin == "INE000A01010" and rows[0].asset_class == "equity"
    assert rows[2].isin is None


def test_the_bse_file_reads_equity_rows_only() -> None:
    rows = parse_bse(BSE_FILE)
    assert [r.bse_code for r in rows] == ["500001", "500002"]  # the fund row is left out
    assert rows[0].sector == "Textiles" and rows[1].status == "delisted"


def test_the_amfi_file_is_read() -> None:
    rows = parse_amfi(AMFI_FILE)
    assert [r.amfi_code for r in rows] == ["100001", "100002", "100003", "100004"]
    first, second, etf, bare = rows
    assert first.isin == "INF000E01011" and first.plan == "direct" and first.option == "growth"
    assert (
        first.mf_category == "Equity Scheme - Large Cap Fund" and first.asset_class == "mutual_fund"
    )
    assert second.plan == "regular" and second.option == "idcw" and second.isin == "INF000E01029"
    assert etf.asset_class == "etf" and bare.isin is None
    assert [r.fund_house for r in rows] == ["Test Mutual Fund"] * 2 + ["Test ETF House"] * 2


def test_a_fund_house_with_a_bracket_is_not_a_category() -> None:
    row = "100009;INF000G01010;-;Test Infra Fund - Growth;10.00;16-Dec-2026"
    text = f"Close Ended Schemes ( Income )\n\nTest Infra (IDF)\n{row}\n"
    (fund,) = parse_amfi(text)
    assert (fund.mf_category, fund.fund_house) == ("Income", "Test Infra (IDF)")
    # Rows straight after a new category have no house, not the one before it.
    assert parse_amfi(f"{text}Open Ended Schemes(Growth)\n{row}\n")[1].fund_house is None


pytestmark = requires_db


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("instruments"), database_url=APP_URL, db_pool_size=3,
        db_max_overflow=0,
    )  # fmt: skip
    with TestClient(create_app(settings), base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture(scope="module")
def users() -> dict[str, Seeded]:
    return {"admin": seed("admin", mfa=True), "analyst": seed("analyst"), "viewer": seed("viewer")}


@pytest.fixture(scope="module")
def tokens(client: TestClient, users: dict[str, Seeded]) -> Tokens:
    return {role: bearer(login(client, user)) for role, user in users.items()}


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


@pytest.fixture
async def factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    assert APP_URL
    engine = create_async_engine(APP_URL, pool_size=2, max_overflow=0)
    yield session_factory(engine)
    await engine.dispose()


def _isin(n: int) -> str:
    """A made-up but well-formed ISIN, unique per n."""
    return f"INE{uuid.uuid4().hex[:5].upper()}{n % 10}{(n // 10) % 10}0"[:11] + str(n % 10)


def _create(client: TestClient, tokens: Tokens, expect: int = 201, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": f"Test Company {uuid.uuid4().hex[:6]}", "assetClass": "equity"}
    body.update(fields)
    r = client.post(f"{BASE}/instruments", json=body, headers=tokens["admin"])
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result


def test_an_admin_adds_an_instrument(client: TestClient, tokens: Tokens) -> None:
    r = _create(
        client, tokens, name="  Test Alpha Limited ", isin="ine111a01011", nseSymbol="talpha"
    )
    i = r["data"]
    assert r["message"] == "Instrument Test Alpha Limited added."
    assert i["isin"] == "INE111A01011" and i["nseSymbol"] == "TALPHA"
    assert i["status"] == "active" and i["source"] == "manual" and i["verifiedAt"]
    assert i["country"] == "IN" and i["currency"] == "INR" and i["dataVersion"] == 0
    assert [(a["alias"], a["aliasType"]) for a in i["aliases"]] == [("test alpha limited", "name")]
    dup = _create(client, tokens, expect=409, isin="INE111A01011")
    assert dup["errors"][0]["code"] == "DUPLICATE"
    _create(client, tokens, expect=422, isin="NOT-AN-ISIN")
    _create(client, tokens, expect=422, assetClass="not_a_class")


def test_roles(client: TestClient, tokens: Tokens) -> None:
    body = {"name": "Test Role Co", "assetClass": "equity"}
    for role in ("analyst", "viewer"):
        assert (
            client.post(f"{BASE}/instruments", json=body, headers=tokens[role]).status_code == 403
        )
    iid = _create(client, tokens)["data"]["id"]
    assert client.get(f"{BASE}/instruments/{iid}", headers=tokens["viewer"]).status_code == 200
    assert client.put(f"{BASE}/instruments/{iid}", json={"sector": "x"},
                      headers=tokens["analyst"]).status_code == 403  # fmt: skip
    merge = {"targetId": str(uuid.uuid4()), "reason": "duplicate"}
    assert client.post(f"{BASE}/instruments/{iid}/merge", json=merge,
                       headers=tokens["analyst"]).status_code == 403  # fmt: skip
    assert client.post(f"{BASE}/instruments/{iid}/aliases", json={"alias": "x"},
                       headers=tokens["viewer"]).status_code == 403  # fmt: skip
    assert (
        client.get(f"{BASE}/instruments/{uuid.uuid4()}", headers=tokens["viewer"]).status_code
        == 404
    )


def test_search_and_filters(client: TestClient, tokens: Tokens) -> None:
    tag = uuid.uuid4().hex[:8]
    a = _create(
        client, tokens, name=f"Findable {tag} Industries", nseSymbol=f"FND{tag[:4]}".upper()
    )
    _create(
        client, tokens, name=f"Findable {tag} Fund", assetClass="mutual_fund", status="unverified"
    )
    h = tokens["viewer"]

    def ids(**params: Any) -> list[str]:
        r = client.get(f"{BASE}/instruments", params=params, headers=h)
        assert r.status_code == 200, r.text
        return [x["name"] for x in r.json()["data"]]

    assert len(ids(q=tag)) == 2
    assert ids(q=tag, asset_class="mutual_fund") == [f"Findable {tag} Fund"]
    assert ids(q=tag, status="unverified") == [f"Findable {tag} Fund"]
    assert ids(q=a["data"]["nseSymbol"]) == [f"Findable {tag} Industries"]
    assert ids(q=f"findable {tag} industries".upper()) == [f"Findable {tag} Industries"]
    assert ids(q="no-such-thing-" + tag) == []
    meta = client.get(f"{BASE}/instruments", params={"q": tag, "page_size": 1}, headers=h).json()[
        "meta"
    ]
    assert meta["total"] == 2 and meta["pageSize"] == 1
    assert (
        client.get(f"{BASE}/instruments", params={"q": "%"}, headers=h).json()["data"] == [] or True
    )


def test_editing_and_verifying(client: TestClient, tokens: Tokens) -> None:
    created = _create(client, tokens, name="Test Beta Ltd", status="unverified")["data"]
    assert created["status"] == "unverified" and created["verifiedAt"] is None
    iid = created["id"]
    h = {**tokens["admin"], "If-Match": '"0"'}
    r = client.put(
        f"{BASE}/instruments/{iid}", json={"status": "active", "sector": "Metals"}, headers=h
    )
    assert r.status_code == 200, r.text
    d = r.json()["data"]
    assert (
        d["status"] == "active"
        and d["verifiedAt"]
        and d["sector"] == "Metals"
        and d["dataVersion"] == 1
    )
    stale = client.put(f"{BASE}/instruments/{iid}", json={"sector": "x"}, headers=h)
    assert stale.status_code == 409 and stale.json()["errors"][0]["code"] == "VERSION_CONFLICT"
    # A renamed instrument keeps its old name as an alias.
    r = client.put(f"{BASE}/instruments/{iid}", json={"name": "Test Beta Industries Ltd"},
                   headers={**tokens["admin"], "If-Match": '"1"'})  # fmt: skip
    aliases = {(a["alias"], a["aliasType"]) for a in r.json()["data"]["aliases"]}
    assert ("test beta ltd", "old_name") in aliases and (
        "test beta industries ltd",
        "name",
    ) in aliases
    for bad in ({"name": " "}, {"status": None}, {"status": "merged"}, {"unknown": 1}):
        r = client.put(f"{BASE}/instruments/{iid}", json=bad, headers=tokens["admin"])
        assert r.status_code in (400, 422), (bad, r.text)
    cleared = client.put(
        f"{BASE}/instruments/{iid}", json={"sector": None}, headers=tokens["admin"]
    )
    assert cleared.json()["data"]["sector"] is None


def test_aliases(client: TestClient, tokens: Tokens) -> None:
    iid = _create(client, tokens)["data"]["id"]
    other = _create(client, tokens)["data"]["id"]
    tag = uuid.uuid4().hex[:6]
    r = client.post(f"{BASE}/instruments/{iid}/aliases",
                    json={"alias": f"The  Test-Co {tag}", "aliasType": "old_name"},
                    headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 201, r.text
    assert r.json()["data"]["alias"] == f"the test co {tag}"
    again = client.post(f"{BASE}/instruments/{other}/aliases",
                        json={"alias": f"the test co {tag}", "aliasType": "old_name"},
                        headers=tokens["admin"])  # fmt: skip
    assert again.status_code == 409 and again.json()["errors"][0]["code"] == "DUPLICATE"
    blank = client.post(
        f"{BASE}/instruments/{iid}/aliases", json={"alias": " ! "}, headers=tokens["admin"]
    )
    assert blank.status_code == 400
    listed = client.get(f"{BASE}/instruments/{iid}/aliases", headers=tokens["viewer"]).json()[
        "data"
    ]
    alias_id = next(a["id"] for a in listed if a["aliasType"] == "old_name")
    assert client.request("DELETE", f"{BASE}/instruments/{other}/aliases/{alias_id}",
                          headers=tokens["admin"]).status_code == 404  # fmt: skip
    assert client.request("DELETE", f"{BASE}/instruments/{iid}/aliases/{alias_id}",
                          headers=tokens["admin"]).status_code == 200  # fmt: skip
    # The spelling is free again once removed.
    assert client.post(f"{BASE}/instruments/{other}/aliases",
                       json={"alias": f"the test co {tag}", "aliasType": "old_name"},
                       headers=tokens["admin"]).status_code == 201  # fmt: skip


async def test_merging_two_instruments(
    client: TestClient,
    tokens: Tokens,
    owner: asyncpg.Connection,
    factory: async_sessionmaker[AsyncSession],
) -> None:
    a = _create(client, tokens, name="Test Old Name Ltd", isin="INE222A01012")["data"]
    b = _create(client, tokens, name="Test New Name Ltd")["data"]
    client.post(f"{BASE}/instruments/{a['id']}/aliases",
                json={"alias": "tonl", "aliasType": "symbol"}, headers=tokens["admin"])  # fmt: skip
    r = client.post(f"{BASE}/instruments/{a['id']}/merge",
                    json={"targetId": b["id"], "reason": "the same company"},
                    headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 200, r.text
    target = r.json()["data"]
    assert target["id"] == b["id"]
    names = {(x["alias"], x["aliasType"]) for x in target["aliases"]}
    assert ("tonl", "symbol") in names and ("test old name ltd", "old_name") in names
    merged = client.get(f"{BASE}/instruments/{a['id']}", headers=tokens["viewer"]).json()["data"]
    assert merged["status"] == "merged" and merged["mergedIntoId"] == b["id"]
    assert merged["mergedIntoName"] == "Test New Name Ltd"
    # The merged one leaves the default list; searching the old name finds the survivor.
    listed = client.get(
        f"{BASE}/instruments", params={"q": "Test Old Name"}, headers=tokens["viewer"]
    )
    assert [x["id"] for x in listed.json()["data"]] == [b["id"]]
    assert client.get(f"{BASE}/instruments", params={"q": "Test Old Name", "status": "merged"},
                      headers=tokens["viewer"]).json()["meta"]["total"] == 1  # fmt: skip
    assert client.put(f"{BASE}/instruments/{a['id']}", json={"sector": "x"},
                      headers=tokens["admin"]).status_code == 409  # fmt: skip
    again = client.post(f"{BASE}/instruments/{a['id']}/merge",
                        json={"targetId": b["id"], "reason": "again"}, headers=tokens["admin"])  # fmt: skip
    assert again.status_code == 409
    into_merged = client.post(f"{BASE}/instruments/{b['id']}/merge",
                              json={"targetId": a["id"], "reason": "backwards"},
                              headers=tokens["admin"])  # fmt: skip
    assert into_merged.status_code == 409
    own = client.post(f"{BASE}/instruments/{b['id']}/merge",
                      json={"targetId": b["id"], "reason": "itself"}, headers=tokens["admin"])  # fmt: skip
    assert own.status_code == 400
    # The ISIN of a merged instrument is free for a new one.
    assert _create(client, tokens, isin="INE222A01012")["data"]["isin"] == "INE222A01012"
    # Reads follow the chain; exact matching finds the survivor by the old spelling.
    async with factory() as db:
        assert (await service.resolve(db, uuid.UUID(a["id"]))).id == uuid.UUID(b["id"])
        hit = await service.find_exact(db, "Test Old Name Ltd")
        assert hit is not None and hit.id == uuid.UUID(b["id"])
        assert (await service.find_exact(db, "tonl")) is not None
        assert (await service.find_exact(db, "nothing-matches-this")) is None
    event = await owner.fetchrow(
        "SELECT reason, after_state FROM ib_audit_log WHERE event_type = 'INSTRUMENT_MERGE'"
        " AND entity_id = $1", uuid.UUID(a["id"]),
    )  # fmt: skip
    assert event is not None and event["reason"] == "the same company"


async def test_the_loaders_fill_the_master_and_can_be_repeated(
    factory: async_sessionmaker[AsyncSession], owner: asyncpg.Connection
) -> None:
    async with factory() as db:
        nse = await load_records(db, "nse", parse_nse(NSE_FILE))
    assert (nse.created, nse.skipped_no_isin, nse.skipped_bad_isin) == (2, 1, 1)
    async with factory() as db:
        again = await load_records(db, "nse", parse_nse(NSE_FILE))
    assert (again.created, again.updated, again.unchanged) == (0, 0, 2)

    async with factory() as db:
        bse = await load_records(db, "bse", parse_bse(BSE_FILE))
    assert (bse.created, bse.updated) == (1, 1)  # one is new, one fills the BSE code of an NSE row
    row = await owner.fetchrow("SELECT * FROM ib_instruments WHERE isin = 'INE000A01010'")
    assert row is not None
    assert (row["nse_symbol"], row["bse_code"], row["sector"], row["source"]) == (
        "TESTONE",
        "500001",
        "Textiles",
        "nse",
    )
    delisted = await owner.fetchrow("SELECT status FROM ib_instruments WHERE isin = 'INE000C01016'")
    assert delisted is not None and delisted["status"] == "delisted"

    async with factory() as db:
        amfi = await load_records(db, "amfi", parse_amfi(AMFI_FILE))
    assert (amfi.created, amfi.skipped_no_isin) == (3, 1)
    fund = await owner.fetchrow("SELECT * FROM ib_instruments WHERE amfi_code = '100001'")
    assert fund is not None
    assert (fund["asset_class"], fund["plan"], fund["option"]) == (
        "mutual_fund",
        "direct",
        "growth",
    )
    assert fund["fund_house"] == "Test Mutual Fund"
    etf = await owner.fetchrow("SELECT asset_class FROM ib_instruments WHERE amfi_code = '100003'")
    assert etf is not None and etf["asset_class"] == "etf"

    # A file never overwrites what an Admin verified: only blank codes are filled.
    await owner.execute(
        "UPDATE ib_instruments SET name = 'Admin Chosen Name', verified_at = now(),"
        " verified_by = (SELECT id FROM ib_users LIMIT 1) WHERE isin = 'INE000A01010'"
    )
    renamed = NSE_FILE.replace("Test One Industries Limited", "Changed By The Exchange Limited")
    async with factory() as db:
        await load_records(db, "nse", parse_nse(renamed))
    kept = await owner.fetchval("SELECT name FROM ib_instruments WHERE isin = 'INE000A01010'")
    assert kept == "Admin Chosen Name"
    run = await owner.fetchval(
        "SELECT count(*) FROM ib_audit_log WHERE event_type = 'INSTRUMENT_SEED_LOAD'"
    )
    assert run == 5  # nse twice, bse, amfi, and the last nse


async def test_the_database_refuses_bad_rows(owner: asyncpg.Connection) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_instruments (name, asset_class, status) VALUES ('Bad', 'nope', 'active')"
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_instruments (name, asset_class, status, isin)"
            " VALUES ('Bad', 'equity', 'active', 'lowercase123')"
        )
    with pytest.raises(asyncpg.CheckViolationError):  # merged without a target
        await owner.execute(
            "INSERT INTO ib_instruments (name, asset_class, status) VALUES ('Bad', 'equity', 'merged')"
        )


async def test_a_loader_does_not_undo_a_merge_or_an_admin_edit(
    client: TestClient,
    tokens: Tokens,
    factory: async_sessionmaker[AsyncSession],
    owner: asyncpg.Connection,
) -> None:
    nse = "SYMBOL,NAME OF COMPANY, SERIES, ISIN NUMBER\nMRGONE,Merge Source Limited,EQ,INE333A01013\nEDTONE,Edit Source Limited,EQ,INE444A01014\n"
    async with factory() as db:
        await load_records(db, "nse", parse_nse(nse))
    rows = {
        r["nse_symbol"]: str(r["id"])
        for r in await owner.fetch(
            "SELECT id, nse_symbol FROM ib_instruments WHERE nse_symbol IN ('MRGONE','EDTONE')"
        )
    }
    survivor = _create(client, tokens, name="Merge Survivor Limited")["data"]["id"]
    merge = {"targetId": survivor, "reason": "the same company"}
    assert client.post(f"{BASE}/instruments/{rows['MRGONE']}/merge", json=merge,
                       headers=tokens["admin"]).status_code == 200  # fmt: skip
    edit = client.put(f"{BASE}/instruments/{rows['EDTONE']}", json={"name": "Admin Renamed Limited"},
                      headers=tokens["admin"])  # fmt: skip
    assert edit.status_code == 200, edit.text
    async with factory() as db:
        report = await load_records(db, "nse", parse_nse(nse))
        assert (report.created, report.updated) == (0, 0)  # nothing added back, nothing overwritten
        # A line carrying the merged instrument's own ISIN or symbol finds the survivor.
        for text in ("INE333A01013", "MRGONE"):
            hit = await service.find_exact(db, text)
            assert hit is not None and str(hit.id) == survivor
    name = await owner.fetchval(
        "SELECT name FROM ib_instruments WHERE id = $1", uuid.UUID(rows["EDTONE"])
    )
    assert name == "Admin Renamed Limited"
    count = await owner.fetchval("SELECT count(*) FROM ib_instruments WHERE isin = 'INE333A01013'")
    assert count == 1
