"""Holders and PAN protection (PLAN.md M2, §17.2, §22.4) against a real database.

Synthetic data only: the PANs below are made up and follow the format, nothing more.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Iterator
from datetime import date, timedelta
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient

from app.db.bootstrap import connect, params_from_url
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db
from tests.test_auth_flow import Seeded, bearer, login, seed

pytestmark = requires_db

BASE = "/api/v1/intelbook"
PAN_P = "ABCPE1234F"  # 4th letter P: an individual
PAN_H = "ABCHE5678K"  # 4th letter H: a HUF


def _pan(type_letter: str) -> str:
    """A fresh made-up PAN with the given 4th letter, so tests do not see each other's PANs."""
    n = uuid.uuid4().int
    letters = "".join(chr(65 + (n >> (5 * i)) % 26) for i in range(4))
    return f"{letters[:3]}{type_letter}{letters[3]}{n % 10000:04d}Z"


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("holders"), database_url=APP_URL, db_pool_size=3,
        db_max_overflow=0,
    )  # fmt: skip
    with TestClient(create_app(settings), base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture(scope="module")
def users() -> dict[str, Seeded]:
    return {"admin": seed("admin", mfa=True), "analyst": seed("analyst"), "viewer": seed("viewer")}


@pytest.fixture(scope="module")
def tokens(client: TestClient, users: dict[str, Seeded]) -> dict[str, dict[str, str]]:
    return {role: bearer(login(client, user)) for role, user in users.items()}


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


def _client(client: TestClient, headers: dict[str, str]) -> str:
    body = {
        "name": f"Dummy Family {uuid.uuid4().hex[:6]}",
        "clientType": "family",
        "businessLines": [{"businessLine": "pms", "category": "individual"}],
    }
    r = client.post(f"{BASE}/clients", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return str(r.json()["data"]["id"])


def _holder(
    client: TestClient,
    headers: dict[str, str],
    client_id: str,
    expect: int = 201,
    **fields: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "holderCode": "RISHI",
        "name": "Rishi Dummy",
        "holderType": "individual",
    }
    body.update(fields)
    r = client.post(f"{BASE}/clients/{client_id}/holders", json=body, headers=headers)
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result


async def _audit(owner: asyncpg.Connection, holder_id: str) -> list[dict[str, Any]]:
    rows = await owner.fetch(
        "SELECT event_type, reason, client_id, user_id, before_state, after_state "
        "FROM ib_audit_log WHERE entity_type = 'holder' AND entity_id = $1 ORDER BY id",
        uuid.UUID(holder_id),
    )
    decoded = []
    for row in rows:
        item = dict(row)
        for key in ("before_state", "after_state"):
            item[key] = json.loads(item[key]) if item[key] is not None else None
        decoded.append(item)
    return decoded


# --- Access --------------------------------------------------------------------------------


def test_every_route_needs_a_token(client: TestClient) -> None:
    some = uuid.uuid4()
    assert client.get(f"{BASE}/clients/{some}/holders").status_code == 401
    assert client.get(f"{BASE}/holders/{some}").status_code == 401
    assert client.post(f"{BASE}/holders/{some}/pan/reveal").status_code == 401


def test_roles(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid, pan=_pan("P"))["data"]["id"]
    viewer = tokens["viewer"]
    assert client.get(f"{BASE}/clients/{cid}/holders", headers=viewer).status_code == 200
    assert client.get(f"{BASE}/holders/{hid}", headers=viewer).status_code == 200
    _holder(client, viewer, cid, expect=403, holderCode="VIEW")
    assert (
        client.put(f"{BASE}/holders/{hid}", json={"name": "X"}, headers=viewer).status_code == 403
    )
    for role in ("viewer", "analyst"):
        r = client.post(f"{BASE}/holders/{hid}/pan/reveal", headers=tokens[role])
        assert r.status_code == 403, role
        r = client.request(
            "DELETE", f"{BASE}/holders/{hid}", json={"reason": "Test reason"}, headers=tokens[role]
        )
        assert r.status_code == 403, role


# --- Create and PAN --------------------------------------------------------------------------


async def test_create_stores_the_pan_only_encrypted(
    client: TestClient,
    tokens: dict[str, Any],
    users: dict[str, Seeded],
    owner: asyncpg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    cid = _client(client, tokens["analyst"])
    r = _holder(
        client, tokens["analyst"], cid, holderCode=" rishi ", pan="abcpe 1234f",
        relation="Self", dateOfBirth="1970-05-01", taxStatus="resident", kycStatus="Verified",
    )  # fmt: skip
    data = r["data"]
    assert r["message"] == "Holder RISHI added."
    assert "meta" not in r  # no warnings
    assert data["holderCode"] == "RISHI"
    assert data["panMasked"] == "XXXXXX234F"
    assert data["clientId"] == cid and data["clientCode"].startswith("CCL-")
    assert PAN_P not in json.dumps(r)

    row = await owner.fetchrow(
        "SELECT pan_encrypted, pan_last_four, pan_hash FROM ib_holders WHERE id = $1",
        uuid.UUID(data["id"]),
    )
    assert row is not None
    assert row["pan_last_four"] == "234F"
    assert PAN_P.encode() not in bytes(row["pan_encrypted"])
    assert len(bytes(row["pan_hash"])) == 32

    audit = await _audit(owner, data["id"])
    assert [a["event_type"] for a in audit] == ["CREATE"]
    assert audit[0]["user_id"] == users["analyst"].id
    assert str(audit[0]["client_id"]) == cid
    assert PAN_P not in json.dumps(audit[0]["after_state"])
    assert audit[0]["after_state"]["tax_id_masked"] == "XXXXXX234F"
    assert all(PAN_P not in record.getMessage() + str(record.__dict__) for record in caplog.records)


def test_pan_and_code_formats(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    for bad in ("ABCDE12345", "ABC1E1234F", "AB", "ABCDE1234"):
        r = _holder(client, tokens["analyst"], cid, expect=400, pan=bad)
        assert r["errors"][0]["field"] == "pan", bad
    for bad in ("A", "TOO-LONG-CODE-X", "NO SPACE", "ÄBC"):
        r = _holder(client, tokens["analyst"], cid, expect=400, holderCode=bad)
        assert r["errors"][0]["field"] == "holderCode", bad
    future = (date.today() + timedelta(days=2)).isoformat()
    r = _holder(client, tokens["analyst"], cid, expect=400, dateOfBirth=future)
    assert r["errors"][0]["field"] == "dateOfBirth"
    _holder(client, tokens["analyst"], cid, expect=422, holderType="minor")


def test_pan_type_mismatch_is_a_warning(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    r = _holder(client, tokens["analyst"], cid, holderCode="RRHUF", holderType="huf", pan=_pan("P"))
    assert [w["code"] for w in r["meta"]["warnings"]] == ["W-121"]
    assert _holder(client, tokens["analyst"], cid, holderCode="RR2", holderType="huf",
                   pan=_pan("H")).get("meta") is None  # fmt: skip


def test_codes_and_pans_are_unique_in_a_client(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    _holder(client, tokens["analyst"], cid, holderCode="ONE", pan=PAN_P)
    dup = _holder(client, tokens["analyst"], cid, expect=409, holderCode="one")
    assert dup["errors"][0] == {"code": "DUPLICATE", "field": "holderCode"}
    same = _holder(client, tokens["analyst"], cid, expect=409, holderCode="TWO", pan=PAN_P)
    assert same["errors"][0]["field"] == "pan"
    assert "ONE" in same["message"]

    other = _client(client, tokens["analyst"])
    r = _holder(client, tokens["analyst"], other, holderCode="ONE", pan=PAN_P)  # same code is fine
    assert r["meta"]["warnings"][0]["code"] == "PAN_ELSEWHERE"


def test_no_holders_for_a_missing_client(client: TestClient, tokens: dict[str, Any]) -> None:
    some = uuid.uuid4()
    assert client.get(f"{BASE}/clients/{some}/holders", headers=tokens["viewer"]).status_code == 404
    _holder(client, tokens["analyst"], str(some), expect=404)


# --- Update ---------------------------------------------------------------------------------


async def test_update_checks_the_version_changes_the_pan_and_is_audited(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    cid = _client(client, tokens["analyst"])
    pan_p, pan_h = _pan("P"), _pan("H")
    hid = _holder(client, tokens["analyst"], cid, pan=pan_p)["data"]["id"]
    url = f"{BASE}/holders/{hid}"
    analyst = tokens["analyst"]

    stale = client.put(url, json={"name": "New"}, headers={**analyst, "If-Match": "5"})
    assert stale.status_code == 409
    r = client.put(url, json={"name": "Rishi New", "pan": pan_h, "holderType": "huf"},
                   headers={**analyst, "If-Match": "0"})  # fmt: skip
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["data"]["dataVersion"] == 1
    assert body["data"]["panMasked"] == f"XXXXXX{pan_h[-4:]}"
    assert body.get("meta") is None  # HUF PAN on a HUF

    r = client.put(url, json={"holderType": "company"}, headers=analyst)
    assert r.json()["meta"]["warnings"][0]["code"] == "W-121"

    unchanged = client.put(url, json={"pan": pan_h.lower()}, headers=analyst).json()["data"]
    assert unchanged["dataVersion"] == 2

    cleared = client.put(url, json={"pan": None}, headers=analyst).json()["data"]
    assert cleared["panMasked"] is None and cleared["dataVersion"] == 3
    row = await owner.fetchrow(
        "SELECT pan_encrypted, pan_hash FROM ib_holders WHERE id = $1", uuid.UUID(hid)
    )
    assert row is not None and row["pan_encrypted"] is None and row["pan_hash"] is None

    audit = await _audit(owner, hid)
    assert [a["event_type"] for a in audit] == ["CREATE", "UPDATE", "UPDATE", "UPDATE"]
    assert audit[1]["before_state"]["tax_id_masked"] == f"XXXXXX{pan_p[-4:]}"
    assert audit[1]["after_state"]["tax_id_masked"] == f"XXXXXX{pan_h[-4:]}"
    assert all(pan_p not in json.dumps(a) and pan_h not in json.dumps(a) for a in
               [a["before_state"] for a in audit] + [a["after_state"] for a in audit])  # fmt: skip


def test_required_fields_and_the_code_cannot_change(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid)["data"]["id"]
    url = f"{BASE}/holders/{hid}"
    r = client.put(url, json={"name": "  "}, headers=tokens["analyst"])
    assert r.status_code == 400 and r.json()["errors"][0]["field"] == "name"
    r = client.put(url, json={"holderType": None}, headers=tokens["analyst"])
    assert r.status_code == 400 and r.json()["errors"][0]["field"] == "holderType"
    assert client.put(url, json={"holderCode": "NEW"}, headers=tokens["analyst"]).status_code == 422


# --- Reveal and delete ----------------------------------------------------------------------


async def test_admin_reveals_the_pan_and_it_is_audited(
    client: TestClient,
    tokens: dict[str, Any],
    users: dict[str, Seeded],
    owner: asyncpg.Connection,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid, pan=PAN_P)["data"]["id"]
    r = client.post(f"{BASE}/holders/{hid}/pan/reveal", headers=tokens["admin"])
    assert r.status_code == 200, r.text
    assert r.json()["data"] == {"pan": PAN_P}
    audit = await _audit(owner, hid)
    assert audit[-1]["event_type"] == "PAN_REVEAL"
    assert audit[-1]["user_id"] == users["admin"].id
    assert any(rec.getMessage() == "PAN revealed" for rec in caplog.records)
    assert all(PAN_P not in rec.getMessage() + str(rec.__dict__) for rec in caplog.records)

    # Each active Admin gets one email job, saved with the audit row: ids only.
    jobs = await owner.fetch(
        "SELECT payload::text AS p FROM ib_jobs WHERE job_type = 'send_email' "
        "AND payload->>'holder_id' = $1", hid,
    )  # fmt: skip
    admins = await owner.fetchval(
        "SELECT count(*) FROM ib_users WHERE role = 'admin' AND is_active "
        "AND password_hash IS NOT NULL"
    )
    assert len(jobs) == admins >= 1
    assert all(PAN_P not in job["p"] for job in jobs)

    nopan = _holder(client, tokens["analyst"], cid, holderCode="NOPAN")["data"]["id"]
    assert client.post(f"{BASE}/holders/{nopan}/pan/reveal",
                       headers=tokens["admin"]).status_code == 404  # fmt: skip


async def test_a_pan_copied_to_another_holder_does_not_decrypt(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    cid = _client(client, tokens["analyst"])
    a = _holder(client, tokens["analyst"], cid, holderCode="AAA", pan=PAN_P)["data"]["id"]
    b = _holder(client, tokens["analyst"], cid, holderCode="BBB", pan=PAN_H)["data"]["id"]
    await owner.execute(
        "UPDATE ib_holders SET pan_encrypted = (SELECT pan_encrypted FROM ib_holders "
        "WHERE id = $1) WHERE id = $2",
        uuid.UUID(a), uuid.UUID(b),
    )  # fmt: skip
    r = client.post(f"{BASE}/holders/{b}/pan/reveal", headers=tokens["admin"])
    assert r.status_code == 500
    assert PAN_P not in r.text


async def test_admin_soft_deletes_and_the_code_stays_reserved(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid, holderCode="GONE")["data"]["id"]
    url = f"{BASE}/holders/{hid}"
    r = client.request("DELETE", url, json={"reason": "Entered twice"}, headers=tokens["admin"])
    assert r.status_code == 200, r.text
    assert client.get(url, headers=tokens["viewer"]).status_code == 404
    listed = client.get(f"{BASE}/clients/{cid}/holders", headers=tokens["viewer"]).json()["data"]
    assert hid not in [h["id"] for h in listed]
    assert (
        _holder(client, tokens["analyst"], cid, expect=409, holderCode="GONE")["errors"][0]["field"]
        == "holderCode"
    )
    audit = await _audit(owner, hid)
    assert audit[-1]["event_type"] == "DELETE" and audit[-1]["reason"] == "Entered twice"


def test_holders_of_a_deleted_client_are_gone(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid)["data"]["id"]
    r = client.request(
        "DELETE", f"{BASE}/clients/{cid}", json={"reason": "Test client"}, headers=tokens["admin"]
    )
    assert r.status_code == 200
    assert client.get(f"{BASE}/holders/{hid}", headers=tokens["viewer"]).status_code == 404
    r = client.put(f"{BASE}/holders/{hid}", json={"name": "X"}, headers=tokens["analyst"])
    assert r.status_code == 404


# --- Database rules -------------------------------------------------------------------------


async def test_the_app_role_cannot_delete_holder_rows() -> None:
    assert APP_URL
    conn = await connect(params_from_url(APP_URL))
    try:
        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute("DELETE FROM ib_holders")
    finally:
        await conn.close()


async def test_the_database_keeps_the_pan_columns_together(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    cid = _client(client, tokens["analyst"])
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_holders (client_id, holder_code, name, holder_type, pan_last_four) "
            "VALUES ($1, 'HALF', 'Half', 'individual', '234F')",
            uuid.UUID(cid),
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_holders (client_id, holder_code, name, holder_type) "
            "VALUES ($1, 'lower', 'Bad code', 'individual')",
            uuid.UUID(cid),
        )


# --- Review fixes ---------------------------------------------------------------------------


def test_a_taken_code_is_refused_before_the_pan_is_looked_at(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    cid = _client(client, tokens["analyst"])
    pan = _pan("P")
    _holder(client, tokens["analyst"], cid, holderCode="KEEP", pan=pan)
    # Same code and the same PAN: the answer is about the code, so it says nothing of the PAN.
    r = _holder(client, tokens["analyst"], cid, expect=409, holderCode="KEEP", pan=pan)
    assert r["errors"][0]["field"] == "holderCode"


def test_a_blank_name_is_refused(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    r = _holder(client, tokens["analyst"], cid, expect=400, name="   ")
    assert r["errors"][0] == {"code": "REQUIRED", "field": "name"}


async def test_the_database_allows_one_live_holder_per_pan_in_a_client(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    cid = _client(client, tokens["analyst"])
    a = _holder(client, tokens["analyst"], cid, holderCode="DBA", pan=_pan("P"))["data"]["id"]
    b = _holder(client, tokens["analyst"], cid, holderCode="DBB", pan=_pan("P"))["data"]["id"]
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute(
            "UPDATE ib_holders SET pan_hash = (SELECT pan_hash FROM ib_holders WHERE id = $1) "
            "WHERE id = $2",
            uuid.UUID(a), uuid.UUID(b),
        )  # fmt: skip


def test_pan_saves_are_rate_limited_per_user(client: TestClient, tokens: dict[str, Any]) -> None:
    limiter = client.app.state.rate_limits["pan"]  # type: ignore[attr-defined]
    saved_limit = limiter.limit
    limiter.limit = 0  # as if this user had used up the window
    try:
        cid = _client(client, tokens["analyst"])
        r = _holder(client, tokens["analyst"], cid, expect=429, holderCode="FAST", pan=_pan("P"))
        assert r["errors"][0]["code"] == "RATE_LIMITED"
        _holder(client, tokens["analyst"], cid, holderCode="NOPAN2")  # no PAN: not limited
    finally:
        limiter.limit = saved_limit


def test_a_holder_of_a_deleted_client_cannot_be_deleted(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid)["data"]["id"]
    client.request(
        "DELETE", f"{BASE}/clients/{cid}", json={"reason": "Test client"}, headers=tokens["admin"]
    )
    r = client.request(
        "DELETE", f"{BASE}/holders/{hid}", json={"reason": "Test reason"}, headers=tokens["admin"]
    )
    assert r.status_code == 404 and r.json()["message"] == "Holder not found."


def test_if_match_errors_name_the_holder(client: TestClient, tokens: dict[str, Any]) -> None:
    cid = _client(client, tokens["analyst"])
    hid = _holder(client, tokens["analyst"], cid)["data"]["id"]
    r = client.put(
        f"{BASE}/holders/{hid}", json={"name": "X"}, headers={**tokens["analyst"], "If-Match": "x"}
    )
    assert r.status_code == 400 and "holder's data version" in r.json()["message"]
