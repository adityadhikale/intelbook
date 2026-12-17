"""Accounts (PLAN.md M2, §9.3, §17.2) against a real database. Synthetic data only."""

from __future__ import annotations

import json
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


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("accounts"), database_url=APP_URL, db_pool_size=3,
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
    client: TestClient, headers: dict[str, str], client_id: str, code: str = "RISHI"
) -> str:
    body = {"holderCode": code, "name": f"Holder {code}", "holderType": "individual"}
    r = client.post(f"{BASE}/clients/{client_id}/holders", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return str(r.json()["data"]["id"])


def _account(
    client: TestClient,
    headers: dict[str, str],
    client_id: str,
    holder_id: str,
    expect: int = 201,
    **fields: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "accountCode": "RISHI-DMT-ZER",
        "holderId": holder_id,
        "accountType": "demat",
        "provider": "Zerodha",
        "isAdvised": True,
    }
    body.update(fields)
    r = client.post(f"{BASE}/clients/{client_id}/accounts", json=body, headers=headers)
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result


def _setup(client: TestClient, tokens: dict[str, dict[str, str]]) -> tuple[str, str]:
    cid = _client(client, tokens["analyst"])
    return cid, _holder(client, tokens["analyst"], cid)


def test_an_analyst_adds_an_account_with_defaults(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    r = _account(client, tokens["analyst"], cid, hid, accountCode="rishi-dmt-zer", label="Zerodha")
    assert r["message"] == "Account RISHI-DMT-ZER added."
    a = r["data"]
    assert a["accountCode"] == "RISHI-DMT-ZER" and a["holderCode"] == "RISHI"
    assert a["currency"] == "INR" and a["status"] == "active" and a["isAdvised"] is True
    assert a["dataVersion"] == 0 and a["clientCode"].startswith("CCL-")
    listed = client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["viewer"]).json()["data"]
    assert [x["accountCode"] for x in listed] == ["RISHI-DMT-ZER"]


def test_roles(client: TestClient, tokens: dict[str, dict[str, str]]) -> None:
    cid, hid = _setup(client, tokens)
    body = {"accountCode": "AC-ONE", "holderId": hid, "accountType": "bank", "provider": "HDFC",
            "isAdvised": False}  # fmt: skip
    r = client.post(f"{BASE}/clients/{cid}/accounts", json=body, headers=tokens["viewer"])
    assert r.status_code == 403
    aid = _account(client, tokens["analyst"], cid, hid, accountCode="AC-ONE")["data"]["id"]
    assert client.get(f"{BASE}/accounts/{aid}", headers=tokens["viewer"]).status_code == 200
    r = client.request(
        "DELETE",
        f"{BASE}/accounts/{aid}",
        json={"reason": "Test reason"},
        headers=tokens["analyst"],
    )
    assert r.status_code == 403
    assert (
        client.get(f"{BASE}/accounts/{uuid.uuid4()}", headers=tokens["viewer"]).status_code == 404
    )


def test_a_viewer_sees_the_external_ref_masked(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    r = _account(
        client, tokens["analyst"], cid, hid, externalRef="IN30123456789012", dpId="IN301234"
    )
    aid = r["data"]["id"]
    assert r["data"]["externalRef"] == "IN30123456789012"  # an Analyst sees it whole
    seen = client.get(f"{BASE}/accounts/{aid}", headers=tokens["viewer"]).json()["data"]
    assert seen["externalRef"] == "XXXX9012"
    assert seen["dpId"] == "XXXX"  # 8 characters or fewer: none of it is shown
    listed = client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["viewer"]).json()["data"]
    assert listed[0]["externalRef"] == "XXXX9012"
    admin = client.get(f"{BASE}/accounts/{aid}", headers=tokens["admin"]).json()["data"]
    assert admin["externalRef"] == "IN30123456789012"


def test_the_code_is_checked_and_unique_within_the_client(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    r = _account(client, tokens["analyst"], cid, hid, expect=400, accountCode="x")
    assert r["errors"][0]["field"] == "accountCode"
    _account(client, tokens["analyst"], cid, hid, accountCode="DUP-1")
    r = _account(client, tokens["analyst"], cid, hid, expect=409, accountCode="dup-1")
    assert r["errors"][0] == {"code": "DUPLICATE", "field": "accountCode"}
    other, other_holder = _setup(client, tokens)  # the same code in another client is fine
    _account(client, tokens["analyst"], other, other_holder, accountCode="DUP-1")


def test_the_holder_must_be_in_the_same_client(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, _ = _setup(client, tokens)
    _, foreign_holder = _setup(client, tokens)
    r = _account(client, tokens["analyst"], cid, foreign_holder, expect=400)
    assert r["errors"][0]["field"] == "holderId"
    r = _account(client, tokens["analyst"], cid, str(uuid.uuid4()), expect=400)
    assert r["errors"][0]["field"] == "holderId"


def test_status_and_dates(client: TestClient, tokens: dict[str, dict[str, str]]) -> None:
    cid, hid = _setup(client, tokens)
    today = date.today()
    soon = (today + timedelta(days=3)).isoformat()
    for fields, field in [
        ({"status": "closed"}, "closedOn"),
        ({"closedOn": today.isoformat()}, "closedOn"),  # active with a closing date
        ({"openedOn": soon}, "openedOn"),
        ({"status": "closed", "openedOn": "2026-05-01", "closedOn": "2026-04-01"}, "closedOn"),
        ({"currency": "RS1"}, "currency"),
    ]:
        r = _account(client, tokens["analyst"], cid, hid, expect=400, **fields)
        assert r["errors"][0]["field"] == field, fields
    r = _account(
        client, tokens["analyst"], cid, hid, accountCode="OLD-1", status="closed",
        openedOn="2020-01-01", closedOn="2024-03-31", currency="usd",
    )  # fmt: skip
    assert r["data"]["currency"] == "USD" and r["data"]["closedOn"] == "2024-03-31"


def test_update_with_if_match_and_clearing(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    other_holder = _holder(client, tokens["analyst"], cid, "NEHA")
    aid = _account(client, tokens["analyst"], cid, hid, label="Old", sleeve="Core Equity")["data"][
        "id"
    ]
    url = f"{BASE}/accounts/{aid}"
    r = client.put(url, json={"label": "New", "sleeve": None}, headers=tokens["analyst"])
    assert r.status_code == 200 and r.json()["data"]["label"] == "New"
    assert r.json()["data"]["sleeve"] is None and r.json()["data"]["dataVersion"] == 1
    stale = {**tokens["analyst"], "If-Match": "0"}
    assert client.put(url, json={"label": "X"}, headers=stale).status_code == 409
    bad = {**tokens["analyst"], "If-Match": "x"}
    r = client.put(url, json={"label": "X"}, headers=bad)
    assert r.status_code == 400 and "account's data version" in r.json()["message"]
    same = client.put(url, json={"label": "New"}, headers=tokens["analyst"]).json()["data"]
    assert same["dataVersion"] == 1  # nothing changed: no new version
    moved = client.put(url, json={"holderId": other_holder}, headers=tokens["analyst"])
    assert moved.json()["data"]["holderCode"] == "NEHA"
    r = client.put(url, json={"provider": "  "}, headers=tokens["analyst"])
    assert r.status_code == 400 and r.json()["errors"][0]["code"] == "REQUIRED"
    r = client.put(url, json={"accountCode": "NEW"}, headers=tokens["analyst"])
    assert r.status_code == 422  # the code does not change here
    closing = client.put(url, json={"status": "closed"}, headers=tokens["analyst"])
    assert closing.status_code == 400 and closing.json()["errors"][0]["field"] == "closedOn"
    r = client.put(
        url, json={"status": "closed", "closedOn": "2025-01-31"}, headers=tokens["analyst"]
    )
    assert r.status_code == 200 and r.json()["data"]["status"] == "closed"


async def test_the_audit_holds_the_ref_masked_only(
    client: TestClient, tokens: dict[str, dict[str, str]], owner: asyncpg.Connection
) -> None:
    cid, hid = _setup(client, tokens)
    aid = _account(client, tokens["analyst"], cid, hid, externalRef="IN30123456789012")["data"][
        "id"
    ]
    client.put(f"{BASE}/accounts/{aid}", json={"label": "L"}, headers=tokens["analyst"])
    # A new reference that ends the same way: the masked audit view needs a marker to show it.
    client.put(
        f"{BASE}/accounts/{aid}",
        json={"externalRef": "IN99999999999012"},
        headers=tokens["analyst"],
    )
    client.request(
        "DELETE", f"{BASE}/accounts/{aid}", json={"reason": "Opened by mistake"},
        headers=tokens["admin"],
    )  # fmt: skip
    rows = await owner.fetch(
        "SELECT event_type, reason, before_state, after_state FROM ib_audit_log "
        "WHERE entity_type = 'account' AND entity_id = $1 ORDER BY id",
        uuid.UUID(aid),
    )
    assert [r["event_type"] for r in rows] == ["CREATE", "UPDATE", "UPDATE", "DELETE"]
    assert json.loads(rows[2]["after_state"])["external_ref_changed"] is True
    assert rows[3]["reason"] == "Opened by mistake"
    dumped = json.dumps([[r["before_state"], r["after_state"]] for r in rows])
    assert "IN30123456789012" not in dumped and "IN99999999999012" not in dumped
    assert json.loads(rows[0]["after_state"])["external_ref_masked"] == "XXXX9012"


def test_delete_keeps_the_code_and_hides_the_account(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    aid = _account(client, tokens["analyst"], cid, hid, accountCode="GONE-1")["data"]["id"]
    r = client.request(
        "DELETE", f"{BASE}/accounts/{aid}", json={"reason": "Wrong client"}, headers=tokens["admin"]
    )
    assert r.status_code == 200
    assert client.get(f"{BASE}/accounts/{aid}", headers=tokens["viewer"]).status_code == 404
    assert (
        client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["viewer"]).json()["data"] == []
    )
    r = _account(client, tokens["analyst"], cid, hid, expect=409, accountCode="GONE-1")
    assert "deleted account" in r["message"]


def test_a_holder_with_accounts_cannot_be_deleted(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    aid = _account(client, tokens["analyst"], cid, hid)["data"]["id"]
    gone = {"reason": "Left the family"}
    r = client.request("DELETE", f"{BASE}/holders/{hid}", json=gone, headers=tokens["admin"])
    assert r.status_code == 409 and r.json()["errors"][0]["code"] == "HAS_ACCOUNTS"
    assert "1 account." in r.json()["message"]
    client.request("DELETE", f"{BASE}/accounts/{aid}", json=gone, headers=tokens["admin"])
    r = client.request("DELETE", f"{BASE}/holders/{hid}", json=gone, headers=tokens["admin"])
    assert r.status_code == 200


def test_accounts_of_a_deleted_client_are_gone(
    client: TestClient, tokens: dict[str, dict[str, str]]
) -> None:
    cid, hid = _setup(client, tokens)
    aid = _account(client, tokens["analyst"], cid, hid)["data"]["id"]
    client.request(
        "DELETE", f"{BASE}/clients/{cid}", json={"reason": "Test client"}, headers=tokens["admin"]
    )
    assert client.get(f"{BASE}/accounts/{aid}", headers=tokens["viewer"]).status_code == 404
    assert client.get(f"{BASE}/clients/{cid}/accounts", headers=tokens["viewer"]).status_code == 404
    r = client.put(f"{BASE}/accounts/{aid}", json={"label": "X"}, headers=tokens["analyst"])
    assert r.status_code == 404 and r.json()["message"] == "Account not found."


async def test_the_database_refuses_a_holder_from_another_client(
    client: TestClient, tokens: dict[str, dict[str, str]], owner: asyncpg.Connection
) -> None:
    cid, hid = _setup(client, tokens)
    _, foreign_holder = _setup(client, tokens)
    aid = _account(client, tokens["analyst"], cid, hid)["data"]["id"]
    with pytest.raises(asyncpg.ForeignKeyViolationError):
        await owner.execute(
            "UPDATE ib_accounts SET holder_id = $1 WHERE id = $2",
            uuid.UUID(foreign_holder), uuid.UUID(aid),
        )  # fmt: skip
