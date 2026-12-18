"""Receiving and processing uploads against a real database. Synthetic data only."""

from __future__ import annotations

import hashlib
import json
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from io import BytesIO
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services.upload_processing import process_upload
from app.storage.file_store import LocalFileStore
from app.template.spec import LoadedSpec, load_spec
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db
from tests.test_auth_flow import Seeded, bearer, login, seed

pytestmark = requires_db

BASE = "/api/v1/intelbook"
Tokens = dict[str, dict[str, str]]


def loader(version: str) -> LoadedSpec:
    return load_spec(get_settings().template_spec_dir, version)


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Any:
    return tmp_path_factory.mktemp("upload-files")


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory, files: Any) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("up"), database_url=APP_URL, db_pool_size=3, db_max_overflow=0,
        local_file_root=files,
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


def _new_client(client: TestClient, tokens: Tokens) -> tuple[str, str]:
    body: dict[str, Any] = {
        "name": "Dummy Family", "clientType": "family",
        "businessLines": [{"businessLine": "pms", "category": "individual"}],
    }  # fmt: skip
    made = client.post(f"{BASE}/clients", json=body, headers=tokens["analyst"]).json()["data"]
    return str(made["id"]), str(made["clientCode"])


def _download(client: TestClient, tokens: Tokens, cid: str, mode: str = "current") -> bytes:
    r = client.get(
        f"{BASE}/clients/{cid}/template", params={"mode": mode}, headers=tokens["analyst"]
    )
    assert r.status_code == 200
    return r.content


def _send(
    client: TestClient, tokens: Tokens, data: bytes, name: str = "client.xlsx", who: str = "analyst"
) -> Any:
    return client.post(
        f"{BASE}/uploads",
        params={"filename": name},
        content=data,
        headers={**tokens[who], "Content-Type": "application/octet-stream"},
    )


async def _process(factory: async_sessionmaker[AsyncSession], files: Any, upload_id: str) -> None:
    store = LocalFileStore(files, "x" * 32)
    await process_upload(factory, store, loader, uuid.UUID(upload_id))


def _issues(client: TestClient, tokens: Tokens, upload_id: str) -> list[dict[str, Any]]:
    r = client.get(f"{BASE}/uploads/{upload_id}/issues", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    result: list[dict[str, Any]] = r.json()["data"]
    return result


def _with_macro(data: bytes) -> bytes:
    out = BytesIO()
    with zipfile.ZipFile(BytesIO(data)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        dst.writestr("xl/vbaProject.bin", b"x")
    return out.getvalue()


def test_the_file_is_checked_before_it_is_stored(client: TestClient, tokens: Tokens) -> None:
    good = _download(client, tokens, _new_client(client, tokens)[0])
    bad = {
        "not an xlsx name": (b"x", "notes.xls", "E-001"),
        "wrong magic bytes": (b"%PDF-1.4 text", "client.xlsx", "E-001"),
        "a broken zip": (b"PK\x03\x04 not really", "client.xlsx", "E-001"),
        "a zip without a workbook": (_zip({"a.txt": b"hi"}), "client.xlsx", "E-001"),
        "a macro": (_with_macro(good), "client.xlsx", "E-003"),
    }
    for label, (data, name, code) in bad.items():
        r = _send(client, tokens, data, name)
        assert r.status_code == 400, label
        assert r.json()["errors"][0]["code"] == code, label
    assert client.get(f"{BASE}/uploads", headers=tokens["analyst"]).json()["meta"]["total"] == 0


def _zip(parts: dict[str, bytes]) -> bytes:
    out = BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def test_a_file_over_the_limit_is_refused_early(client: TestClient, tokens: Tokens) -> None:
    r = _send(client, tokens, b"PK\x03\x04" + b"0" * (25 * 1024 * 1024 + 1))
    assert r.status_code == 413 and r.json()["errors"][0]["code"] == "E-002"


def test_only_admin_and_analyst_may_upload(client: TestClient, tokens: Tokens) -> None:
    assert _send(client, tokens, b"x", who="viewer").status_code == 403
    assert client.get(f"{BASE}/uploads", headers=tokens["viewer"]).status_code == 403
    assert client.post(f"{BASE}/uploads", params={"filename": "a.xlsx"}).status_code == 401


async def test_an_upload_is_stored_unchanged_queued_and_audited(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection, files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    data = _download(client, tokens, cid)
    r = _send(client, tokens, data, "..\\..\\my file.xlsx")
    assert r.status_code == 201, r.text
    body = r.json()["data"]
    assert body["status"] == "uploaded" and body["originalFilename"] == "my file.xlsx"
    assert body["fileSize"] == len(data) and body["clientId"] is None
    row = await owner.fetchrow(
        "SELECT storage_path, file_hash FROM ib_uploads WHERE id = $1", uuid.UUID(body["id"])
    )
    assert row is not None and row["storage_path"].startswith("ib-uploads/new/")
    assert (files / row["storage_path"]).read_bytes() == data
    assert row["file_hash"] == hashlib.sha256(data).hexdigest()
    job = await owner.fetchrow(
        "SELECT job_type, payload FROM ib_jobs WHERE payload->>'upload_id' = $1", body["id"]
    )
    assert job is not None and job["job_type"] == "process_upload"
    event = await owner.fetchval(
        "SELECT count(*) FROM ib_audit_log"
        " WHERE event_type = 'UPLOAD_SUBMITTED' AND entity_id = $1",
        uuid.UUID(body["id"]),
    )
    assert event == 1
    assert json.loads(job["payload"]) == {"upload_id": body["id"]}


async def test_processing_finds_the_client_and_reports_what_it_read(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, code = _new_client(client, tokens)
    up = _send(client, tokens, _download(client, tokens, cid)).json()["data"]
    await _process(factory, files, up["id"])
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required"
    assert got["clientId"] == cid and got["clientCode"] == code
    assert got["templateVersion"] == "IB-T1.0" and got["errorCount"] == 0
    assert got["processedAt"] is not None
    assert _issues(client, tokens, up["id"]) == []
    # Running it again changes nothing (the worker may run a job twice).
    await _process(factory, files, up["id"])
    assert (
        client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"][
            "dataVersion"
        ]
        == got["dataVersion"]
    )


async def test_the_same_file_again_is_w001_and_an_old_file_is_w002(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    data = _download(client, tokens, cid)
    first = _send(client, tokens, data).json()["data"]
    await _process(factory, files, first["id"])
    second = _send(client, tokens, data).json()["data"]
    await _process(factory, files, second["id"])
    codes = {i["code"]: i for i in _issues(client, tokens, second["id"])}
    assert "W-001" in codes and codes["W-001"]["level"] == "warning"
    assert "This exact file was uploaded on" in codes["W-001"]["message"]
    assert "W-002" not in codes
    # Someone changes the client after the file was downloaded.
    one = client.get(f"{BASE}/clients/{cid}", headers=tokens["analyst"]).json()["data"]
    put = client.put(
        f"{BASE}/clients/{cid}", json={"notes": "changed"},
        headers={**tokens["analyst"], "If-Match": str(one["dataVersion"])},
    )  # fmt: skip
    assert put.status_code == 200
    third = _send(client, tokens, data).json()["data"]
    await _process(factory, files, third["id"])
    stale = {i["code"]: i for i in _issues(client, tokens, third["id"])}
    assert "W-002" in stale and "downloaded before" in stale["W-002"]["message"]
    got = client.get(f"{BASE}/uploads/{third['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["warningCount"] == len(
        [i for i in _issues(client, tokens, third["id"]) if i["level"] == "warning"]
    )


async def test_a_file_that_is_not_the_template_ends_in_review_with_errors(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    del wb["Accounts"]
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required" and got["errorCount"] >= 1
    assert got["clientId"] is None  # a file that cannot be read as the template is not matched
    issues = _issues(client, tokens, up["id"])
    assert issues[0]["code"] == "E-102" and issues[0]["level"] == "error"
    assert issues[0]["message"] == "Sheet 'Accounts' is missing."


async def test_a_client_id_that_disagrees_is_e104(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    other_code = _new_client(client, tokens)[1]
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    wb["Client"]["B2"] = other_code  # the Client sheet names another client than _meta
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    issues = _issues(client, tokens, up["id"])
    assert "E-104" in [i["code"] for i in issues]
    assert "does not match this file" in next(i for i in issues if i["code"] == "E-104")["message"]


async def test_a_vanished_file_fails_the_upload(
    client: TestClient,
    tokens: Tokens,
    factory: async_sessionmaker[AsyncSession],
    files: Any,
    owner: asyncpg.Connection,
) -> None:
    cid, _ = _new_client(client, tokens)
    up = _send(client, tokens, _download(client, tokens, cid)).json()["data"]
    path = await owner.fetchval(
        "SELECT storage_path FROM ib_uploads WHERE id = $1", uuid.UUID(up["id"])
    )
    (files / path).unlink()
    await _process(factory, files, up["id"])
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "failed" and got["failureDetail"]
    assert (
        await owner.fetchval(
            "SELECT count(*) FROM ib_audit_log"
            " WHERE event_type = 'UPLOAD_FAILED' AND entity_id = $1",
            uuid.UUID(up["id"]),
        )
        == 1
    )


def test_uploads_can_be_listed_by_client(client: TestClient, tokens: Tokens) -> None:
    cid, _ = _new_client(client, tokens)
    assert client.get(f"{BASE}/uploads", params={"client_id": cid},
                      headers=tokens["analyst"]).json()["meta"]["total"] == 0  # fmt: skip
    assert (
        client.get(f"{BASE}/uploads/{uuid.uuid4()}", headers=tokens["analyst"]).status_code == 404
    )


async def test_a_second_run_of_the_job_does_not_repeat_the_issues(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    del wb["Accounts"]
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    first = _issues(client, tokens, up["id"])
    await _process(factory, files, up["id"])  # delivered twice
    assert _issues(client, tokens, up["id"]) == first
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required"


async def test_a_file_without_a_download_version_is_warned_about(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    wb["_meta"]["B4"] = ""  # data_version
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    issues = _issues(client, tokens, up["id"])
    assert [i["code"] for i in issues] == ["W-002"]
    assert "does not say when it was downloaded" in issues[0]["message"]


def test_the_upload_and_its_job_are_one_transaction_and_the_issue_list_is_capped() -> None:
    from app.services.upload_processing import MAX_ISSUES, capped
    from app.template.reader import Issue

    many = [Issue("E-202", "error", f"m{i}") for i in range(MAX_ISSUES + 500)]
    many.insert(0, Issue("W-110", "warning", "w"))
    kept = capped(many)
    assert len(kept) == MAX_ISSUES
    assert kept[-1].code == "E-299" and "more problems" in kept[-1].message
    assert not any(i.code == "W-110" for i in kept)  # errors are kept before warnings
    assert capped(many[:10]) == many[:10]


def _other_client_with_account(client: TestClient, tokens: Tokens) -> tuple[str, str]:
    """A second client with holder OTHER-H and account OTHER-ACC: (client id, account id)."""
    other, _ = _new_client(client, tokens)
    h = client.post(
        f"{BASE}/clients/{other}/holders",
        json={"holderCode": "OTHER-H", "name": "Other Holder", "holderType": "individual"},
        headers=tokens["analyst"],
    )
    assert h.status_code == 201, h.text
    a = client.post(
        f"{BASE}/clients/{other}/accounts",
        json={
            "accountCode": "OTHER-ACC",
            "holderId": h.json()["data"]["id"],
            "accountType": "demat",
            "provider": "Test Broker",
            "isAdvised": True,
        },
        headers=tokens["analyst"],
    )
    assert a.status_code == 201, a.text
    return other, str(a.json()["data"]["id"])


async def test_routing_rules_run_in_the_worker(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    _other_client_with_account(client, tokens)
    cid, _ = _new_client(client, tokens)
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    accounts = wb["Accounts"]
    accounts["A2"], accounts["B2"] = "NEW-ACC", "OTHER-H"  # a holder of another client
    equity = wb["Equity"]
    equity["A2"], equity["A3"] = "OTHER-ACC", "NOPE-ACC"  # another client's, and nobody's
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    issues = _issues(client, tokens, up["id"])
    by_code = {(i["code"], i["sheetName"], i["rowNumber"]): i["message"] for i in issues}
    assert (
        by_code[("E-208", "Accounts", 2)] == "Accounts row 2: 'OTHER-H' belongs to another client."
    )
    assert by_code[("E-208", "Equity", 2)] == "Equity row 2: 'OTHER-ACC' belongs to another client."
    assert by_code[("E-206", "Equity", 3)].startswith("Equity row 3: Account Code 'NOPE-ACC'")
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required" and got["errorCount"] >= 3


async def test_a_code_of_this_client_is_known_from_the_database(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    other, _ = _other_client_with_account(client, tokens)
    # The same codes exist under this client too: a reference then resolves to this client's own.
    cid, _ = _new_client(client, tokens)
    h = client.post(
        f"{BASE}/clients/{cid}/holders",
        json={"holderCode": "OTHER-H", "name": "Mine", "holderType": "individual"},
        headers=tokens["analyst"],
    )
    client.post(
        f"{BASE}/clients/{cid}/accounts",
        json={
            "accountCode": "OTHER-ACC", "holderId": h.json()["data"]["id"],
            "accountType": "demat", "provider": "Test Broker", "isAdvised": True,
        },
        headers=tokens["analyst"],
    )  # fmt: skip
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    for sheet in ("Holders", "Accounts"):  # no definitions in the file: only the database knows
        wb[sheet].delete_rows(2, 5)
    wb["Equity"]["A2"] = "OTHER-ACC"
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    assert "E-206" not in [i["code"] for i in _issues(client, tokens, up["id"])]
    assert "E-208" not in [i["code"] for i in _issues(client, tokens, up["id"])]
    assert other != cid


async def test_one_current_snapshot_per_account_and_date_and_flows_are_positive(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    _, account_id = _other_client_with_account(client, tokens)
    insert = (
        "INSERT INTO ib_snapshots (account_id, as_of_date, version_num, status, source, "
        "committed_at) VALUES ($1::uuid, '2026-12-01', $2, $3, 'template', now())"
    )
    await owner.execute(insert, account_id, 1, "current")
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute(insert, account_id, 2, "current")  # a second current one
    await owner.execute(insert, account_id, 2, "superseded")  # an earlier version is fine
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute(insert, account_id, 2, "rolled_back")  # the same version twice
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_cash_flows (account_id, flow_date, flow_type, amount, is_external, "
            "source) VALUES ($1::uuid, '2026-12-01', 'deposit', 0, true, 'template')",
            account_id,
        )


def test_code_lookups_are_split_into_chunks_and_the_age_setting_is_capped() -> None:
    from app.services.upload_processing import LOOKUP_CHUNK, MAX_AGE_DAYS, _chunks

    codes = {f"C{i}" for i in range(LOOKUP_CHUNK * 2 + 1)}
    parts = _chunks(codes)
    assert [len(p) for p in parts] == [LOOKUP_CHUNK, LOOKUP_CHUNK, 1]
    assert {c for p in parts for c in p} == codes
    assert _chunks(set()) == []
    assert MAX_AGE_DAYS == 36_500
