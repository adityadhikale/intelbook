"""Receiving and processing uploads against a real database. Synthetic data only."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
import zipfile
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from io import BytesIO
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.models.job import Job
from app.models.upload import UploadIssue
from app.services.upload_processing import _carry_over, fail_abandoned, process_upload
from app.storage.file_store import FileStoreUnavailableError, LocalFileStore
from app.template.spec import LoadedSpec, load_spec
from app.template.writer import TemplateRequest, write_template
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
    app = create_app(settings)
    # These modules send many files a minute as one user; the limit has its own test.
    app.state.rate_limits["upload"].limit = 1000
    with TestClient(app, base_url="https://testserver") as test_client:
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


def test_uploads_are_limited_per_user(client: TestClient, tokens: Tokens) -> None:
    limiter = client.app.state.rate_limits["upload"]  # type: ignore[attr-defined]
    before, limiter.limit = limiter.limit, 0
    try:
        r = _send(client, tokens, b"x")
    finally:
        limiter.limit = before
    assert r.status_code == 429 and r.json()["errors"][0]["code"] == "RATE_LIMITED"
    assert _send(client, tokens, b"x").status_code == 400  # the file is looked at again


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


async def test_an_unknown_client_id_asks_to_create_the_client(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    code = "CCL-000777"
    wb = load_workbook(
        BytesIO(write_template(loader("IB-T1.0"), TemplateRequest(client_code=code)))
    )
    sheet = wb["Client"]
    sheet["B3"], sheet["B4"], sheet["B9"] = "Brand New Family", "family", "prospect"
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required" and got["clientId"] is None
    (ask,) = [i for i in _issues(client, tokens, up["id"]) if i["code"] == "D-105"]
    assert ask["level"] == "decision"
    assert ask["message"].startswith(f"Create new client {code}?")
    commit = client.post(f"{BASE}/uploads/{up['id']}/commit", headers=tokens["analyst"])
    assert commit.status_code == 409 and "create the new client" in commit.json()["message"]

    url = f"{BASE}/uploads/{up['id']}/new-client"
    lines = {"businessLines": [{"businessLine": "pms", "category": "nri"}]}
    assert client.post(url, json=lines, headers=tokens["viewer"]).status_code == 403
    bad = {"businessLines": [{"businessLine": "outer_pms", "category": "nri"}]}
    assert client.post(url, json=bad, headers=tokens["analyst"]).status_code == 400
    r = client.post(url, json=lines, headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    assert r.json()["data"]["clientCode"] == code and r.json()["data"]["status"] == "uploaded"
    found = client.get(f"{BASE}/clients", params={"q": code}, headers=tokens["analyst"])
    (made,) = found.json()["data"]
    assert (made["name"], made["clientType"], made["status"]) == (
        "Brand New Family", "family", "prospect",
    )  # fmt: skip
    assert [(x["businessLine"], x["category"]) for x in made["businessLines"]] == [("pms", "nri")]
    assert client.post(url, json=lines, headers=tokens["analyst"]).status_code == 409  # not now

    await _process(factory, files, up["id"])  # the checks run again, against the new client
    again = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert again["status"] == "review_required" and again["clientId"] == made["id"]
    assert "D-105" not in [i["code"] for i in _issues(client, tokens, up["id"])]


async def test_an_upload_waits_for_the_storage_to_come_back(
    client: TestClient,
    tokens: Tokens,
    factory: async_sessionmaker[AsyncSession],
    files: Any,
    owner: asyncpg.Connection,
) -> None:
    class Away(LocalFileStore):
        async def get(self, path: str) -> bytes:
            raise FileStoreUnavailableError("storage returned 502")

    cid, _ = _new_client(client, tokens)
    up = _send(client, tokens, _download(client, tokens, cid)).json()["data"]

    def status() -> str:
        got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
        return str(got["status"])

    async def job(state: str) -> None:
        await owner.execute(
            "UPDATE ib_jobs SET status = $2 WHERE payload->>'upload_id' = $1", up["id"], state
        )

    away = Away(files, "x" * 32)
    with pytest.raises(FileStoreUnavailableError):  # the job is tried again
        await process_upload(factory, away, loader, uuid.UUID(up["id"]))
    await fail_abandoned(factory)
    assert status() == "processing"  # its job still has attempts left
    await job("failed")
    await fail_abandoned(factory)
    assert status() == "failed"
    # Run again: the new job is waiting, so the old failed one no longer counts.
    r = client.post(f"{BASE}/uploads/{up['id']}/reprocess", headers=tokens["analyst"])
    assert r.status_code < 300, r.text
    await fail_abandoned(factory)
    assert status() == "uploaded"
    await _process(factory, files, up["id"])
    assert status() not in ("uploaded", "processing", "failed")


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

    # Only warnings: the summary can be acknowledged, and a stale file is never left out.
    soft = [Issue("W-308", "warning", f"m{i}") for i in range(MAX_ISSUES + 5)]
    soft.append(Issue("W-002", "warning", "stale"))
    kept = capped(soft)
    assert len(kept) == MAX_ISSUES
    assert (kept[-1].code, kept[-1].level) == ("W-299", "warning")
    assert kept[-1].message == "7 more warnings and notes are not listed: 7 W-308."
    assert any(i.code == "W-002" for i in kept)
    # One error among them is listed, and blocks as itself.
    kept = capped([*soft, Issue("E-202", "error", "bad")])
    assert any(i.code == "E-202" for i in kept) and kept[-1].level == "warning"
    # A decision that is left out still blocks.
    undecided = [Issue("D-321", "decision", f"m{i}") for i in range(MAX_ISSUES + 5)]
    assert capped(undecided)[-1].level == "error"
    # So does a guessed instrument, which nobody would have been asked to confirm; it and the
    # warnings about amounts are kept before the minor ones, whatever their order in the file.
    guessed = [Issue("W-320", "warning", f"m{i}") for i in range(MAX_ISSUES + 5)]
    assert capped(guessed)[-1].code == "E-299"
    mixed = [*soft, Issue("W-302", "warning", "tie-out"), Issue("W-320", "warning", "confirm")]
    kept = capped(mixed)
    assert {"W-302", "W-320", "W-002"} <= {i.code for i in kept}
    assert kept[-1].message == "9 more warnings and notes are not listed: 9 W-308."
    # Only notes left out: nothing to acknowledge.
    notes = [Issue("I-401", "info", f"m{i}") for i in range(MAX_ISSUES + 5)]
    assert (capped(notes)[-1].code, capped(notes)[-1].level) == ("I-299", "info")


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


# --- instrument matching, end to end ---------------------------------------------------------


def _valid_isin(seed: str) -> str:
    from app.template.validate import isin_check_digit_ok

    body = ("INE" + seed.upper())[:11]
    return next(body + d for d in "0123456789" if isin_check_digit_ok(body + d))


def _instrument(client: TestClient, tokens: Tokens, **fields: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"assetClass": "equity", **fields}
    r = client.post(f"{BASE}/instruments", json=body, headers=tokens["admin"])
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()["data"]
    return data


async def test_lines_are_matched_to_the_instrument_master_in_the_worker(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    isin_a, isin_d = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    _instrument(client, tokens, name=f"Dbmatch Alpha {tag} Ltd", isin=isin_a)  # by ISIN
    _instrument(client, tokens, name=f"Dbmatch Beta Industries {tag} Ltd")  # by fuzzy name
    gamma = _instrument(client, tokens, name=f"Dbmatch Gamma {tag} Ltd")  # by alias
    r = client.post(f"{BASE}/instruments/{gamma['id']}/aliases",
                    json={"alias": f"Dbmatch Gamma {tag}"}, headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 201, r.text
    old = _instrument(client, tokens, name=f"Dbmatch Old {tag} Ltd", isin=isin_d)
    survivor = _instrument(client, tokens, name=f"Dbmatch Survivor {tag} Ltd", status="unverified")
    merged = client.post(f"{BASE}/instruments/{old['id']}/merge",
                         json={"targetId": survivor["id"], "reason": "duplicate"},
                         headers=tokens["admin"])  # fmt: skip
    assert merged.status_code == 200, merged.text

    sym = _instrument(client, tokens, name=f"Dbmatch Symbolic {tag} Ltd")
    r = client.post(f"{BASE}/instruments/{sym['id']}/aliases", headers=tokens["admin"],
                    json={"alias": f"Zzqx Wvut {tag}", "aliasType": "symbol"})  # fmt: skip
    assert r.status_code == 201, r.text

    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-M", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-M", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    rows = [
        (f"Dbmatch Alpha {tag}", isin_a),  # row 2: ISIN
        (f"Dbmatch Beta Industries {tag} Limited", None),  # row 3: fuzzy, 100
        (f"Unknown Entity {uuid.uuid4().hex[:8]}", None),  # row 4: nothing
        (f"Dbmatch Gamma {tag}", None),  # row 5: alias
        (f"Dbmatch Old {tag}", isin_d),  # row 6: a merged instrument's ISIN
        (f"Zzqx Wvut {tag}", None),  # row 7: only a symbol alias: not a name match
    ]
    ws = wb["Equity"]
    for offset, (name, isin) in enumerate(rows):
        row = 2 + offset
        ws[f"A{row}"], ws[f"B{row}"], ws[f"C{row}"], ws[f"D{row}"] = (
            "ACC-M", date(2026, 12, 1), name, isin,
        )  # fmt: skip
        ws[f"F{row}"], ws[f"G{row}"], ws[f"I{row}"], ws[f"K{row}"] = "Y", 1, 100, 120
    glob = wb["Global & Offshore"]
    for col, value in zip("ABCEFIJKL", ("ACC-M", date(2026, 12, 1), f"Dbmatch Fx {tag}",
                          "other", 1, 1, 1, "USD", 84), strict=True):  # fmt: skip
        glob[f"{col}2"] = value
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])

    issues = _issues(client, tokens, up["id"])
    seen = {(i["code"], i["sheetName"], i["rowNumber"]): i for i in issues}
    assert not {k for k in seen if k[0].startswith("E-")}, [i["message"] for i in issues]
    assert (("W-320", "Equity", 3)) in seen and seen[("W-320", "Equity", 3)]["level"] == "warning"
    assert seen[("D-322", "Equity", 4)]["level"] == "decision"
    assert ("W-323", "Equity", 6) in seen  # the survivor is unverified: the merge was followed
    assert survivor["name"] in seen[("W-323", "Equity", 6)]["message"]
    for row in (2, 5):  # exact matches raise nothing
        assert not [k for k in seen if k[1] == "Equity" and k[2] == row], seen
    assert ("D-324", "Equity", 6) not in seen  # the merge target's name is not "very different"
    assert ("D-322", "Equity", 7) in seen  # a symbol alias does not match a free-text name
    assert ("D-322", "Global & Offshore", 2) in seen  # no such instrument
    assert ("W-312", "Global & Offshore", 2) in seen  # USD line on an INR account
    got = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert got["status"] == "review_required" and got["errorCount"] == 0


def test_matching_lookups_are_chunked() -> None:
    from app.services.instrument_matching import CHUNK, SYMBOL_CHUNK, _chunks

    values = {f"S{i}" for i in range(SYMBOL_CHUNK * 2 + 1)}
    assert [len(c) for c in _chunks(values, SYMBOL_CHUNK)] == [SYMBOL_CHUNK, SYMBOL_CHUNK, 1]
    assert 3 * SYMBOL_CHUNK < 32_767 and CHUNK < 32_767
    assert _chunks(set()) == []


async def test_the_change_set_is_staged_against_the_current_snapshot(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from datetime import UTC, datetime
    from decimal import Decimal

    from sqlalchemy import select

    from app.models.holdings import HoldingLine, Snapshot
    from app.models.upload import Upload, UploadBatch, UploadChange, UploadIssue

    tag = uuid.uuid4().hex[:6]
    isin_a, isin_b = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    alpha = _instrument(client, tokens, name=f"Dbchg Alpha {tag} Ltd", isin=isin_a)
    beta = _instrument(client, tokens, name=f"Dbchg Beta {tag} Ltd", isin=isin_b)
    isin_g = _valid_isin(uuid.uuid4().hex[:8])
    gamma = _instrument(client, tokens, name=f"Dbchg Gamma {tag} Ltd", isin=isin_g)
    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-C", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-C", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    made = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    account_id = uuid.UUID(made.json()["data"]["id"])

    snapshot_id = uuid.uuid4()
    async with factory() as db:  # a committed snapshot: the commit itself is week 5
        db.add(Snapshot(
            id=snapshot_id, account_id=account_id, as_of_date=date(2026, 11, 30), version_num=1,
            status="current", source="migration", invested_inr=Decimal(2000),
            market_value_inr=Decimal(2400), line_count=2, committed_at=datetime.now(UTC),
        ))  # fmt: skip
        await db.flush()
        for instrument in (alpha, beta):
            db.add(HoldingLine(
                snapshot_id=snapshot_id, instrument_id=uuid.UUID(instrument["id"]),
                quantity=Decimal(10), currency="INR", fx_rate=Decimal(1),
                invested_native=Decimal(1000), market_value_native=Decimal(1200),
                invested_inr=Decimal(1000), market_value_inr=Decimal(1200), is_advised=True,
            ))  # fmt: skip
        await db.commit()

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Equity"]
    rows = [
        (f"Dbchg Alpha {tag}", isin_a, 12, 1000, 1500),
        (f"Dbchg Gamma {tag}", isin_g, 1, 100, 120),
    ]
    for offset, (name, isin, qty, invested, value) in enumerate(rows):
        row = 2 + offset
        ws[f"A{row}"], ws[f"B{row}"], ws[f"C{row}"], ws[f"D{row}"] = (
            "ACC-C", date(2026, 12, 1), name, isin,
        )  # fmt: skip
        ws[f"F{row}"], ws[f"G{row}"], ws[f"I{row}"], ws[f"K{row}"] = "Y", qty, invested, value
    ws["J3"] = 50  # 1 x 50 against 120: W-301, which belongs to the added row
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])

    async with factory() as db:
        upload = (
            await db.execute(select(Upload).where(Upload.id == uuid.UUID(up["id"])))
        ).scalar_one()
        assert upload.status == "review_required", upload.failure_detail
        assert (upload.added_count, upload.updated_count, upload.removed_count) == (1, 1, 1)
        (batch,) = (
            await db.execute(select(UploadBatch).where(UploadBatch.upload_id == upload.id))
        ).scalars()
        assert (batch.account_code, batch.account_id, batch.as_of_date) == (
            "ACC-C", account_id, date(2026, 12, 1),
        )  # fmt: skip
        assert (batch.invested_before, batch.value_before) == (Decimal(2000), Decimal(2400))
        assert (batch.invested_after, batch.value_after) == (Decimal(1100), Decimal(1620))
        assert (batch.rows_parsed, batch.rows_matched) == (2, 2)
        changes = {
            (c.change_type, c.row_number): c
            for c in (
                await db.execute(
                    select(UploadChange).where(
                        UploadChange.upload_id == upload.id,
                        UploadChange.entity_type == "holding_line",
                    )
                )
            ).scalars()
        }
        assert set(changes) == {("updated", 2), ("added", 3), ("removed", None)}
        updated = changes[("updated", 2)]
        assert updated.changed_fields == ["quantity", "market_value"]
        assert (updated.matched_instrument_id, updated.match_method, updated.batch_id) == (
            uuid.UUID(alpha["id"]), "isin", batch.id,
        )  # fmt: skip
        assert updated.target_id is not None and updated.old_values is not None
        added = changes[("added", 3)]
        added_id = str(added.id)
        assert added.matched_instrument_id == uuid.UUID(gamma["id"]) and added.target_id is None
        assert changes[("removed", None)].natural_key == beta["id"]
        issues = (
            (await db.execute(select(UploadIssue).where(UploadIssue.upload_id == upload.id)))
            .scalars()
            .all()
        )
        by_code = {i.code: i for i in issues}
        assert by_code["W-301"].change_id == added.id  # the issue points at its row
        assert by_code["W-304"].change_id == changes[("removed", None)].id  # linked too

    r = client.get(f"{BASE}/uploads/{up['id']}/review", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    review = r.json()["data"]
    (b,) = review["batches"]
    assert (b["accountCode"], b["asOfDate"], b["valueBefore"], b["valueAfter"]) == (
        "ACC-C", "2026-12-01", "2400.0000", "1620.0000",
    )  # fmt: skip
    (sheet,) = [s for s in review["sheets"] if s["sheetName"] == "Equity"]
    assert sheet == {
        "sheetName": "Equity",
        "added": 1,
        "updated": 1,
        "unchanged": 0,
        "removed": 1,
        "missing": 0,
    }  # the removed line is shown on the sheet its asset class belongs to
    assert review["issueCounts"]["error"] == 0

    r = client.get(
        f"{BASE}/uploads/{up['id']}/changes", params={"sheet": "Equity"}, headers=tokens["analyst"]
    )
    data = r.json()["data"]
    assert r.json()["meta"]["total"] == 3
    assert [(c["changeType"], c["rowNumber"]) for c in data][:2] == [("updated", 2), ("added", 3)]
    updated = next(c for c in data if c["changeType"] == "updated")
    assert updated["changedFields"] == ["quantity", "market_value"]
    assert updated["oldValues"]["quantity"] == "10.00000000"
    assert updated["newValues"]["quantity"] == "12"
    assert updated["instrumentName"] == alpha["name"] and updated["matchMethod"] == "isin"
    removed = next(c for c in data if c["changeType"] == "removed")
    assert removed["instrumentName"] == beta["name"]  # a sold line is named too
    assert removed["rowNumber"] is None and removed["matchedInstrumentId"] is None
    only = client.get(
        f"{BASE}/uploads/{up['id']}/changes",
        params={"change_type": "added", "sheet": "Equity"},
        headers=tokens["analyst"],
    ).json()
    assert [c["rowNumber"] for c in only["data"]] == [3]
    assert only["meta"]["total"] == 1
    bad = client.get(f"{BASE}/uploads/{up['id']}/changes", params={"change_type": "nope"},
                     headers=tokens["analyst"])  # fmt: skip
    assert bad.status_code == 422
    one = client.get(f"{BASE}/uploads/{up['id']}", headers=tokens["analyst"]).json()["data"]
    assert one["removedCount"] == 1 and one["addedCount"] >= 1 and one["updatedCount"] >= 1
    linked = [i for i in _issues(client, tokens, up["id"]) if i["code"] == "W-301"]
    assert linked and linked[0]["changeId"] == added_id


async def test_a_holding_of_a_merged_instrument_is_compared_as_the_survivor(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from datetime import UTC, datetime
    from decimal import Decimal

    from sqlalchemy import select

    from app.models.holdings import HoldingLine, Snapshot
    from app.models.upload import UploadChange

    tag = uuid.uuid4().hex[:6]
    isin_old, isin_new = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    old = _instrument(client, tokens, name=f"Dbmrg Old {tag} Ltd", isin=isin_old)
    new = _instrument(client, tokens, name=f"Dbmrg New {tag} Ltd", isin=isin_new)
    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-G", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-G", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    made = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    snapshot_id = uuid.uuid4()
    async with factory() as db:
        db.add(Snapshot(
            id=snapshot_id, account_id=uuid.UUID(made.json()["data"]["id"]),
            as_of_date=date(2026, 11, 30), version_num=1, status="current", source="migration",
            invested_inr=Decimal(1000), market_value_inr=Decimal(1200), line_count=1,
            committed_at=datetime.now(UTC),
        ))  # fmt: skip
        await db.flush()
        db.add(HoldingLine(
            snapshot_id=snapshot_id, instrument_id=uuid.UUID(old["id"]), quantity=Decimal(10),
            currency="INR", fx_rate=Decimal(1), invested_native=Decimal(1000),
            market_value_native=Decimal(1200), invested_inr=Decimal(1000),
            market_value_inr=Decimal(1200), is_advised=True,
        ))  # fmt: skip
        await db.commit()
    merged = client.post(f"{BASE}/instruments/{old['id']}/merge", headers=tokens["admin"],
                         json={"targetId": new["id"], "reason": "renamed"})  # fmt: skip
    assert merged.status_code == 200, merged.text

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Equity"]
    ws["A2"], ws["B2"], ws["C2"], ws["D2"] = (
        "ACC-G",
        date(2026, 12, 1),
        f"Dbmrg New {tag}",
        isin_new,
    )
    ws["F2"], ws["G2"], ws["I2"], ws["K2"] = "Y", 10, 1000, 1200
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    async with factory() as db:
        found = (
            (
                await db.execute(
                    select(UploadChange).where(
                        UploadChange.upload_id == uuid.UUID(up["id"]),
                        UploadChange.entity_type == "holding_line",
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [c.change_type for c in found] == ["unchanged"]  # not added plus removed
    assert not [i for i in _issues(client, tokens, up["id"]) if i["code"] == "W-304"]


async def test_a_person_decides_an_instrument_and_the_checks_run_again(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    tag = uuid.uuid4().hex[:6]
    isin_a, isin_b = _valid_isin(uuid.uuid4().hex[:8]), _valid_isin(uuid.uuid4().hex[:8])
    _instrument(client, tokens, name=f"Dec Alpha {tag} Ltd", isin=isin_a)
    beta = _instrument(client, tokens, name=f"Dec Beta {tag} Ltd", isin=isin_b)
    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-D", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-D", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))
    ws = wb["Equity"]
    rows = [(f"Dec Alpha {tag}", isin_a), (f"Totally Unknown {tag} Corp", None)]
    for offset, (name, isin) in enumerate(rows):
        r = 2 + offset
        ws[f"A{r}"], ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = "ACC-D", date(2026, 12, 1), name, isin
        ws[f"F{r}"], ws[f"G{r}"], ws[f"I{r}"], ws[f"K{r}"] = "Y", 5, 500, 600  # fmt: skip
    ws["J2"] = 50  # 5 x 50 against 600: W-301, a warning to acknowledge
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    uid = up["id"]

    def changes() -> list[dict[str, Any]]:
        r = client.get(f"{BASE}/uploads/{uid}/changes", headers=tokens["analyst"])
        assert r.status_code == 200, r.text
        data: list[dict[str, Any]] = r.json()["data"]
        return data

    unknown = next(c for c in changes() if c["rowNumber"] == 3)
    assert unknown["matchedInstrumentId"] is None and unknown["decision"] is None
    before = _issues(client, tokens, uid)
    warning = next(i for i in before if i["level"] == "warning" and i["code"] != "W-002")

    # Acknowledging: one warning, then the rest of its code; errors and the stale check refuse.
    url = f"{BASE}/uploads/{uid}/issues/{warning['id']}/acknowledge"
    assert client.post(url, headers=tokens["viewer"]).status_code == 403
    r = client.post(url, headers=tokens["analyst"])
    assert r.status_code == 200 and r.json()["data"]["acknowledged"] == 1
    again = client.post(url, headers=tokens["analyst"])
    assert again.json()["data"]["acknowledged"] == 0  # nothing new, no second audit row
    bulk = client.post(
        f"{BASE}/uploads/{uid}/issues/acknowledge",
        json={"code": warning["code"]},
        headers=tokens["analyst"],
    )
    assert bulk.status_code == 200
    stale = client.post(
        f"{BASE}/uploads/{uid}/issues/acknowledge", json={"code": "W-002"},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert stale.status_code in (404, 422)
    missing = client.post(
        f"{BASE}/uploads/{uid}/issues/acknowledge", json={"code": "W-999"},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert missing.status_code == 404

    # Deciding: pick an instrument. It is saved at once and takes effect on the next run.
    pick = client.post(
        f"{BASE}/uploads/{uid}/matches/{unknown['id']}",
        json={"action": "pick", "instrumentId": beta["id"]},
        headers=tokens["analyst"],
    )
    assert pick.status_code == 200, pick.text
    assert pick.json()["data"]["decision"] == {
        "action": "pick", "instrumentId": beta["id"], "applied": False,
    }  # fmt: skip
    bad = client.post(
        f"{BASE}/uploads/{uid}/matches/{unknown['id']}", json={"action": "pick"},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert bad.status_code == 422
    nope = client.post(
        f"{BASE}/uploads/{uid}/matches/{unknown['id']}", json={"action": "shrug"},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert nope.status_code == 422

    # Reprocessing: a new run; the decision is applied and the acknowledgement is kept.
    r = client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    assert r.status_code == 200 and r.json()["data"]["run"] == 2
    again = client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    assert again.status_code == 409  # already waiting to be checked
    await _process(factory, files, uid)
    decided = next(c for c in changes() if c["rowNumber"] == 3)
    assert decided["matchedInstrumentId"] == beta["id"] and decided["matchMethod"] == "manual"
    assert decided["decision"]["applied"] is True and decided["changeType"] == "added"
    after = _issues(client, tokens, uid)
    kept = [i for i in after if i["code"] == warning["code"] and i["message"] == warning["message"]]
    assert kept and all(i["acknowledged"] for i in kept)
    # "N more are not listed" may stand for other warnings on the next run: never kept.
    async with factory() as db, db.begin():
        db.add(
            UploadIssue(
                upload_id=uuid.UUID(uid), run_no=1, code="W-299", level="warning",
                message="1 more", acknowledged_at=datetime.now(UTC),
            )
        )  # fmt: skip
    carried = {key[0] for key in (await _carry_over(factory, uuid.UUID(uid), 2)).acks}
    assert warning["code"] in carried and "W-299" not in carried
    assert not any(i["code"] in ("D-321", "W-320") and i["rowNumber"] == 3 for i in after)
    run2 = client.get(f"{BASE}/uploads/{uid}/review", headers=tokens["analyst"]).json()["data"]
    assert sum(s["added"] for s in run2["sheets"]) == 2  # only the current run is counted

    # A new instrument can be chosen instead.
    c3 = next(c for c in changes() if c["rowNumber"] == 3)
    made = client.post(
        f"{BASE}/uploads/{uid}/matches/{c3['id']}", json={"action": "create"},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert made.status_code == 200
    client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    await _process(factory, files, uid)
    created = next(c for c in changes() if c["rowNumber"] == 3)
    assert created["matchedInstrumentId"] is None and created["matchMethod"] == "created"
    assert created["decision"] == {"action": "create", "instrumentId": None, "applied": True}
    assert created["changeType"] == "added"

    # The stale-file override is an Admin's, with a reason, and only for a stale file.
    url = f"{BASE}/uploads/{uid}/stale-override"
    assert client.post(url, json={"reason": "ok"}, headers=tokens["analyst"]).status_code == 403
    r = client.post(url, json={"reason": "  "}, headers=tokens["admin"])
    assert r.status_code in (409, 422)
    assert client.post(url, json={"reason": "Seen"}, headers=tokens["admin"]).status_code == 409

    # The file with the problems marked.
    r = client.get(f"{BASE}/uploads/{uid}/error-file", headers=tokens["analyst"])
    assert r.status_code == 200 and "problems marked" in r.headers["content-disposition"]
    marked = load_workbook(BytesIO(r.content))
    assert marked.properties.creator == "CREST"
    shaded = {c.fill.start_color.rgb for c in marked["Equity"][2] if c.fill and c.fill.fill_type}
    assert "00FFEB9C" in shaded  # the W-301 warning on row 2 is marked amber
    assert any(c.comment for c in marked["Equity"][2])  # and says what is wrong
    assert (
        load_workbook(BytesIO(out.getvalue()))["Equity"]["A2"].fill.fill_type is None
    )  # original untouched


async def test_the_other_sheets_are_staged_and_missing_items_can_be_marked(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    cid, _ = _new_client(client, tokens)
    ids = {}
    for code in ("H-E1", "H-E2"):
        body = {"holderCode": code, "name": f"Holder {code}", "holderType": "individual"}
        made = client.post(f"{BASE}/clients/{cid}/holders", json=body, headers=tokens["analyst"])
        ids[code] = made.json()["data"]["id"]
    acct = {
        "accountCode": "ACC-E", "holderId": ids["H-E1"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])

    wb = load_workbook(BytesIO(_download(client, tokens, cid)))

    def column(sheet: str, header: str) -> int:
        return next(c.column for c in wb[sheet][1] if c.value == header)

    holders = wb["Holders"]
    gone = next(r for r in range(2, 10) if holders.cell(r, 1).value == "H-E2")
    for c in range(1, holders.max_column + 1):
        holders.cell(gone, c).value = None  # H-E2 is not in the file any more
    wb["Accounts"].cell(2, column("Accounts", "Provider")).value = "New Broker"
    holders.cell(5, 1).value = "H-E3"  # a new holder
    holders.cell(5, 2).value = "New Holder"
    holders.cell(5, 3).value = "individual"
    out = BytesIO()
    wb.save(out)
    up = _send(client, tokens, out.getvalue()).json()["data"]
    await _process(factory, files, up["id"])
    uid = up["id"]

    def changes(sheet: str) -> list[dict[str, Any]]:
        r = client.get(
            f"{BASE}/uploads/{uid}/changes", params={"sheet": sheet}, headers=tokens["analyst"]
        )
        assert r.status_code == 200, r.text
        data: list[dict[str, Any]] = r.json()["data"]
        return data

    kinds = {c["naturalKey"]: c["changeType"] for c in changes("Holders")}
    assert kinds == {"h-e1": "unchanged", "h-e2": "missing", "h-e3": "added"}
    (acc,) = changes("Accounts")
    assert acc["changeType"] == "updated" and acc["newValues"]["provider"] == "New Broker"
    assert acc["entityType"] == "account"
    sheets = {
        s["sheetName"]: s
        for s in client.get(f"{BASE}/uploads/{uid}/review", headers=tokens["analyst"]).json()[
            "data"
        ]["sheets"]
    }
    assert sheets["Holders"]["missing"] == 1 and sheets["Holders"]["added"] == 1
    one = client.get(f"{BASE}/uploads/{uid}", headers=tokens["analyst"]).json()["data"]
    assert one["missingCount"] == 1 and one["addedCount"] >= 1 and one["updatedCount"] >= 1

    missing = next(c for c in changes("Holders") if c["changeType"] == "missing")
    assert missing["applyMissing"] is False and missing["rowNumber"] is None
    url = f"{BASE}/uploads/{uid}/missing/{missing['id']}"
    assert client.post(url, json={"apply": True}, headers=tokens["viewer"]).status_code == 403
    assert client.post(url, json={"apply": True}, headers=tokens["analyst"]).status_code == 403
    r = client.post(url, json={"apply": True}, headers=tokens["admin"])  # removing a holder
    assert r.status_code == 200 and r.json()["data"]["applyMissing"] is True
    held = next(c for c in changes("Holders") if c["changeType"] == "added")
    bad = client.post(
        f"{BASE}/uploads/{uid}/missing/{held['id']}", json={"apply": True},
        headers=tokens["analyst"],
    )  # fmt: skip
    assert bad.status_code == 422  # only a missing item can be marked

    # The mark survives a re-run of the checks.
    client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
    await _process(factory, files, uid)
    again = next(c for c in changes("Holders") if c["changeType"] == "missing")
    assert again["applyMissing"] is True and again["id"] != missing["id"]
    assert not any(
        c["naturalKey"] == "h-e1" and c["changeType"] != "unchanged" for c in changes("Holders")
    )


async def _clear_warnings(client: TestClient, tokens: Tokens, uid: str) -> None:
    for code in {i["code"] for i in _issues(client, tokens, uid) if i["level"] == "warning"}:
        if code != "W-002":
            client.post(
                f"{BASE}/uploads/{uid}/issues/acknowledge", json={"code": code},
                headers=tokens["analyst"],
            )  # fmt: skip


async def test_an_upload_is_committed_as_new_snapshot_versions(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    from decimal import Decimal

    from sqlalchemy import select

    from app.models.audit import AuditLog
    from app.models.client import Client
    from app.models.holdings import HoldingLine, Snapshot
    from app.models.instrument import Instrument, InstrumentAlias
    from app.models.upload import Upload

    tag = uuid.uuid4().hex[:6]
    isin_a, isin_b, isin_g = (_valid_isin(uuid.uuid4().hex[:8]) for _ in range(3))
    alpha = _instrument(client, tokens, name=f"Com Alpha {tag} Ltd", isin=isin_a)
    beta = _instrument(client, tokens, name=f"Com Beta {tag} Ltd", isin=isin_b)
    gamma = _instrument(client, tokens, name=f"Com Gamma {tag} Ltd", isin=isin_g)
    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-K", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-K", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    made = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    account_id = uuid.UUID(made.json()["data"]["id"])

    def book(rows: list[tuple[str, str | None, int]]) -> bytes:
        wb = load_workbook(BytesIO(_download(client, tokens, cid)))
        ws = wb["Equity"]
        for offset, (name, isin, qty) in enumerate(rows):
            r = 2 + offset
            ws[f"A{r}"], ws[f"B{r}"], ws[f"C{r}"], ws[f"D{r}"] = (
                "ACC-K", date(2026, 12, 1), name, isin,
            )  # fmt: skip
            ws[f"F{r}"], ws[f"G{r}"], ws[f"I{r}"], ws[f"K{r}"] = "Y", qty, qty * 100, qty * 120
        out = BytesIO()
        wb.save(out)
        return out.getvalue()

    # --- first upload: both lines are new; the date is new, so this is version 1.
    up = _send(client, tokens, book([(alpha["name"], isin_a, 10), (beta["name"], isin_b, 5)]))
    uid = up.json()["data"]["id"]
    await _process(factory, files, uid)
    review = client.get(f"{BASE}/uploads/{uid}/review", headers=tokens["analyst"]).json()["data"]
    assert review["blockers"] == [] or {b["code"] for b in review["blockers"]} == {"warnings"}
    await _clear_warnings(client, tokens, uid)
    url = f"{BASE}/uploads/{uid}/commit"
    assert client.post(url, headers=tokens["viewer"]).status_code == 403
    r = client.post(url, headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    assert r.json()["data"]["status"] == "committed"
    assert client.post(url, headers=tokens["analyst"]).status_code == 409  # only once
    async with factory() as db:
        snaps = list(
            (await db.execute(select(Snapshot).where(Snapshot.account_id == account_id))).scalars()
        )
        assert [(s.version_num, s.status, s.line_count) for s in snaps] == [(1, "current", 2)]
        assert snaps[0].invested_inr == Decimal(1500) and snaps[0].market_value_inr == Decimal(1800)
        lines = (
            (await db.execute(select(HoldingLine).where(HoldingLine.snapshot_id == snaps[0].id)))
            .scalars()
            .all()
        )
        assert {line.instrument_id for line in lines} == {
            uuid.UUID(alpha["id"]),
            uuid.UUID(beta["id"]),
        }
        committed = (
            await db.execute(select(Upload).where(Upload.id == uuid.UUID(uid)))
        ).scalar_one()
        assert committed.committed_at is not None and committed.committed_by is not None
        version = (
            await db.execute(select(Client.data_version).where(Client.id == uuid.UUID(cid)))
        ).scalar_one()
        assert version == committed.processed_against_version + 1  # type: ignore[operator]
        kinds = {
            e.event_type
            for e in (
                await db.execute(select(AuditLog).where(AuditLog.client_id == uuid.UUID(cid)))
            ).scalars()
        }
        assert {"UPLOAD_COMMITTED", "CREATE"} <= kinds

    # --- a second upload for the same date: a new version; one line is created, one picked.
    odd = f"Odd Spelling {tag} Holdings"
    up = _send(
        client,
        tokens,
        book([(alpha["name"], isin_a, 12), (f"Brand New {tag} Corp", None, 3), (odd, None, 2)]),
        name="second.xlsx",
    )
    uid2 = up.json()["data"]["id"]
    await _process(factory, files, uid2)
    changes = client.get(
        f"{BASE}/uploads/{uid2}/changes", params={"sheet": "Equity"}, headers=tokens["analyst"]
    ).json()["data"]
    new = next(c for c in changes if c["instrumentName"] == f"Brand New {tag} Corp")
    odd_change = next(c for c in changes if c["instrumentName"] == odd)
    client.post(
        f"{BASE}/uploads/{uid2}/matches/{new['id']}",
        json={"action": "create"},
        headers=tokens["analyst"],
    )
    client.post(
        f"{BASE}/uploads/{uid2}/matches/{odd_change['id']}",
        json={"action": "pick", "instrumentId": gamma["id"]},
        headers=tokens["analyst"],
    )
    blocked = client.post(f"{BASE}/uploads/{uid2}/commit", headers=tokens["analyst"])
    assert blocked.status_code == 409  # the decisions are saved but not yet applied
    assert "rerun" in {e["code"] for e in blocked.json().get("errors", [])}
    client.post(f"{BASE}/uploads/{uid2}/reprocess", headers=tokens["analyst"])
    await _process(factory, files, uid2)
    await _clear_warnings(client, tokens, uid2)
    r = client.post(f"{BASE}/uploads/{uid2}/commit", headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    async with factory() as db:
        snaps = list(
            (
                await db.execute(
                    select(Snapshot)
                    .where(Snapshot.account_id == account_id)
                    .order_by(Snapshot.version_num)
                )
            ).scalars()
        )
        assert [(s.version_num, s.status) for s in snaps] == [(1, "superseded"), (2, "current")]
        assert snaps[1].supersedes_id == snaps[0].id and snaps[1].line_count == 3
        made_instrument = (
            await db.execute(select(Instrument).where(Instrument.name == f"Brand New {tag} Corp"))
        ).scalar_one()
        assert (made_instrument.status, made_instrument.source) == ("unverified", "upload")
        from app.services.instruments import normalise_name

        alias = (
            await db.execute(
                select(InstrumentAlias).where(
                    InstrumentAlias.alias_normalised == normalise_name(odd)
                )
            )
        ).scalar_one()
        assert alias.instrument_id == uuid.UUID(gamma["id"]) and alias.alias_type == "name"

    # --- a third upload is discarded: nothing changes.
    up = _send(client, tokens, book([(alpha["name"], isin_a, 99)]), name="third.xlsx")
    uid3 = up.json()["data"]["id"]
    await _process(factory, files, uid3)
    r = client.post(
        f"{BASE}/uploads/{uid3}/discard", json={"reason": "wrong file"}, headers=tokens["analyst"]
    )
    assert r.status_code == 200 and r.json()["data"]["status"] == "discarded"
    assert (
        client.post(
            f"{BASE}/uploads/{uid3}/discard", json={}, headers=tokens["analyst"]
        ).status_code
        == 409
    )
    assert (
        client.post(f"{BASE}/uploads/{uid3}/commit", headers=tokens["analyst"]).status_code == 409
    )
    async with factory() as db:
        count = (
            (await db.execute(select(Snapshot).where(Snapshot.account_id == account_id)))
            .scalars()
            .all()
        )
        assert len(count) == 2


async def test_two_commits_at_once_that_add_the_same_instruments(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession], files: Any
) -> None:
    """The second one waits for the first and is told to check again, not a server error."""
    tag = uuid.uuid4().hex[:6]
    names = [f"Twin {word} {tag} Ltd" for word in ("Alpha", "Beta", "Gamma")]
    isins = [_valid_isin(f"{int(tag, 16) % 10**7:07d}{n}") for n in range(3)]
    ready = []
    for order in ((0, 1, 2), (2, 1, 0)):
        cid, _ = _other_client_with_account(client, tokens)
        wb = load_workbook(BytesIO(_download(client, tokens, cid)))
        ws = wb["Equity"]
        at = {str(c.value): c.column for c in ws[1] if c.value}
        for row, n in enumerate(order, 2):
            for header, value in {
                "Account Code": "OTHER-ACC", "As-of Date": date(2026, 11, 30),
                "Instrument Name": names[n], "ISIN": isins[n], "Listed (Y/N)": "Y", "Quantity": 10,
                "Invested (₹)": 1000, "Current Value (₹)": 1200,
            }.items():  # fmt: skip
                ws.cell(row, at[header]).value = value
        out = BytesIO()
        wb.save(out)
        uid = _send(client, tokens, out.getvalue()).json()["data"]["id"]
        await _process(factory, files, uid)
        changes = client.get(
            f"{BASE}/uploads/{uid}/changes", params={"sheet": "Equity"}, headers=tokens["analyst"]
        ).json()["data"]
        for change in changes:
            r = client.post(
                f"{BASE}/uploads/{uid}/matches/{change['id']}", json={"action": "create"},
                headers=tokens["analyst"],
            )  # fmt: skip
            assert r.status_code == 200, r.text
        client.post(f"{BASE}/uploads/{uid}/reprocess", headers=tokens["analyst"])
        await _process(factory, files, uid)
        await _clear_warnings(client, tokens, uid)
        ready.append(uid)
    done = await asyncio.gather(
        *(
            asyncio.to_thread(
                client.post, f"{BASE}/uploads/{uid}/commit", headers=tokens["analyst"]
            )
            for uid in ready
        )
    )
    assert sorted(r.status_code for r in done) == [200, 409], [r.text for r in done]
    refused = next(r for r in done if r.status_code == 409)
    assert "now exists" in refused.json()["message"]


async def test_many_new_rows_are_one_statement(factory: async_sessionmaker[AsyncSession]) -> None:
    async with factory() as db:
        sent: list[str] = []
        engine = db.get_bind()
        listener = lambda _c, _u, statement, *_: sent.append(statement)  # noqa: E731
        event.listen(engine, "before_cursor_execute", listener)
        db.add_all([Job(id=uuid.uuid4(), job_type="test", payload={"n": n}) for n in range(50)])
        await db.flush()
        await db.rollback()
        event.remove(engine, "before_cursor_execute", listener)
    assert len([s for s in sent if s.startswith("INSERT INTO ib_jobs")]) == 1


async def test_snapshot_timeline_diff_and_restore(
    client: TestClient, tokens: Tokens, factory: async_sessionmaker[AsyncSession]
) -> None:
    from datetime import UTC, datetime
    from decimal import Decimal

    from sqlalchemy import select

    from app.models.audit import AuditLog
    from app.models.client import Client
    from app.models.holdings import HoldingLine, Snapshot

    tag = uuid.uuid4().hex[:6]
    alpha = _instrument(client, tokens, name=f"Snap Alpha {tag} Ltd", isin=_valid_isin(tag + "aa"))
    beta = _instrument(client, tokens, name=f"Snap Beta {tag} Ltd", isin=_valid_isin(tag + "bb"))
    cid, _ = _new_client(client, tokens)
    holder = {"holderCode": "H-S", "name": "Holder", "holderType": "individual"}
    h = client.post(f"{BASE}/clients/{cid}/holders", json=holder, headers=tokens["analyst"])
    acct = {
        "accountCode": "ACC-S", "holderId": h.json()["data"]["id"], "accountType": "demat",
        "provider": "Test Broker", "isAdvised": True,
    }  # fmt: skip
    made = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=tokens["analyst"])
    account_id = uuid.UUID(made.json()["data"]["id"])
    day = date(2026, 12, 1)

    def line(snapshot: Snapshot, instrument: str, qty: int) -> HoldingLine:
        return HoldingLine(
            id=uuid.uuid4(), snapshot_id=snapshot.id, instrument_id=uuid.UUID(instrument),
            quantity=Decimal(qty), currency="INR", fx_rate=Decimal(1),
            invested_inr=Decimal(qty * 100), market_value_native=Decimal(qty * 120),
            market_value_inr=Decimal(qty * 120), is_advised=True,
        )  # fmt: skip

    async with factory() as db:
        v1 = Snapshot(id=uuid.uuid4(), account_id=account_id, as_of_date=day, version_num=1,
                      status="superseded", source="template", line_count=2,
                      invested_inr=Decimal(1500), market_value_inr=Decimal(1800),
                      committed_at=datetime.now(UTC))  # fmt: skip
        db.add(v1)
        await db.flush()
        db.add_all([line(v1, alpha["id"], 10), line(v1, beta["id"], 5)])
        v2 = Snapshot(id=uuid.uuid4(), account_id=account_id, as_of_date=day, version_num=2,
                      status="current", source="template", supersedes_id=v1.id, line_count=1,
                      invested_inr=Decimal(1200), market_value_inr=Decimal(1440),
                      committed_at=datetime.now(UTC))  # fmt: skip
        db.add(v2)
        await db.flush()
        db.add(line(v2, alpha["id"], 12))
        await db.commit()
        ids = (str(v1.id), str(v2.id))

    h_ = tokens["viewer"]
    t = client.get(f"{BASE}/accounts/{account_id}/snapshots", headers=h_).json()["data"]
    assert [(s["versionNum"], s["status"]) for s in t] == [(2, "current"), (1, "superseded")]
    one = client.get(f"{BASE}/snapshots/{ids[0]}", headers=h_).json()["data"]
    assert len(one["lines"]) == 2 and one["lines"][0]["instrumentName"].startswith("Snap Alpha")

    d = client.get(f"{BASE}/snapshots/diff", params={"from": ids[0], "to": ids[1]}, headers=h_)
    assert d.status_code == 200, d.text
    rows = {r["instrumentName"]: r for r in d.json()["data"]["rows"]}
    assert rows[alpha["name"]]["changeType"] == "changed"
    assert "quantity" in rows[alpha["name"]]["changedFields"]
    assert rows[beta["name"]]["changeType"] == "removed"

    url = f"{BASE}/snapshots/{ids[0]}/restore"
    assert (
        client.post(url, json={"reason": "wrong commit"}, headers=tokens["analyst"]).status_code
        == 403
    )
    assert client.post(url, json={"reason": "x"}, headers=tokens["admin"]).status_code == 422
    assert (
        client.post(
            f"{BASE}/snapshots/{ids[1]}/restore",
            json={"reason": "no need"},
            headers=tokens["admin"],
        ).status_code
        == 409
    )
    r = client.post(url, json={"reason": "wrong commit"}, headers=tokens["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["data"]["versionNum"] == 3 and r.json()["data"]["lineCount"] == 2
    async with factory() as db:
        snaps = list(
            (
                await db.execute(
                    select(Snapshot)
                    .where(Snapshot.account_id == account_id)
                    .order_by(Snapshot.version_num)
                )
            ).scalars()
        )
        assert [(s.version_num, s.status) for s in snaps] == [
            (1, "superseded"),
            (2, "superseded"),
            (3, "current"),
        ]
        assert snaps[2].supersedes_id == snaps[1].id and "Restored version 1" in (
            snaps[2].edit_reason or ""
        )
        copied = (
            (await db.execute(select(HoldingLine).where(HoldingLine.snapshot_id == snaps[2].id)))
            .scalars()
            .all()
        )
        assert sorted(line_.quantity for line_ in copied) == [Decimal(5), Decimal(10)]
        kinds = {
            e.event_type
            for e in (
                await db.execute(select(AuditLog).where(AuditLog.client_id == uuid.UUID(cid)))
            ).scalars()
        }
        assert "SNAPSHOT_RESTORE" in kinds
        version = (
            await db.execute(select(Client.data_version).where(Client.id == uuid.UUID(cid)))
        ).scalar_one()
        assert version >= 1
