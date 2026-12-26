"""Products, client investments and fee terms (PLAN.md M8, §17.2) against a real database.
Synthetic data only."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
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
Headers = dict[str, str]
Tokens = dict[str, Headers]


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("products"), database_url=APP_URL, db_pool_size=3,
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


def _product(
    client: TestClient, tokens: Tokens, expect: int = 201, **fields: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": f"Dummy Fund {uuid.uuid4().hex[:6]}",
        "businessLine": "pms",
        "productType": "pms",
    }
    body.update(fields)
    r = client.post(f"{BASE}/products", json=body, headers=tokens["admin"])
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result


def _account(client: TestClient, tokens: Tokens, product_id: str | None = None) -> tuple[str, str]:
    """A client, a holder and an account; returns (client id, account id)."""
    h = tokens["analyst"]
    body = {"name": f"Dummy Family {uuid.uuid4().hex[:6]}", "clientType": "family",
            "businessLines": [{"businessLine": "pms", "category": "individual"}]}  # fmt: skip
    cid = client.post(f"{BASE}/clients", json=body, headers=h).json()["data"]["id"]
    hid = client.post(
        f"{BASE}/clients/{cid}/holders",
        json={"holderCode": "RISHI", "name": "Holder", "holderType": "individual"},
        headers=h,
    ).json()["data"]["id"]
    acct: dict[str, Any] = {"accountCode": "RISHI-PMS", "holderId": hid, "accountType": "pms",
                            "provider": "Dummy PMS", "isAdvised": True}  # fmt: skip
    if product_id:
        acct["productId"] = product_id
    r = client.post(f"{BASE}/clients/{cid}/accounts", json=acct, headers=h)
    assert r.status_code == 201, r.text
    return str(cid), str(r.json()["data"]["id"])


def _investment(
    client: TestClient,
    tokens: Tokens,
    account_id: str,
    product_id: str,
    expect: int = 201,
    **fields: Any,
) -> dict[str, Any]:
    body: dict[str, Any] = {"productId": product_id, "startDate": "2025-04-01"}
    body.update(fields)
    r = client.post(
        f"{BASE}/accounts/{account_id}/investments", json=body, headers=tokens["analyst"]
    )
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result


def test_the_agreed_products_are_seeded(client: TestClient, tokens: Tokens) -> None:
    rows = client.get(f"{BASE}/products", headers=tokens["viewer"]).json()["data"]
    names = {p["name"]: p for p in rows}
    for name in ("RIA Only", "CREST Value Fund", "Alpha Yield Fund", "Pinetree", "Countercyclical",
                 "ARGA", "Maximal", "Alt", "Others"):  # fmt: skip
        assert name in names
    assert names["RIA Only"]["businessLine"] == "ria"
    assert names["CREST Value Fund"]["businessLine"] == "pms"
    assert names["Pinetree"]["businessLine"] == "outer_pms"
    assert names["Pinetree"]["productType"] == "other"  # the type is not confirmed yet


def test_admin_manages_products(client: TestClient, tokens: Tokens) -> None:
    r = _product(client, tokens, name="  Dummy Alpha  ", manager="Dummy Manager")
    p = r["data"]
    assert p["name"] == "Dummy Alpha" and r["message"] == "Product Dummy Alpha added."
    assert p["currency"] == "INR" and p["status"] == "active" and p["dataVersion"] == 0
    dup = _product(client, tokens, expect=409, name="Dummy Alpha")
    assert dup["errors"][0]["code"] == "DUPLICATE"
    for same in ("DUMMY ALPHA", "Dummy  Alpha"):  # a template could not tell them apart
        dup = _product(client, tokens, expect=409, name=same)
        assert dup["errors"][0]["code"] == "DUPLICATE"
        assert dup["message"] == "A product named Dummy Alpha already exists."
    other = _product(client, tokens, name="Dummy Beta")["data"]
    r = client.put(
        f"{BASE}/products/{other['id']}", json={"name": "dummy alpha"}, headers=tokens["admin"]
    )
    assert r.status_code == 409 and r.json()["errors"][0]["code"] == "DUPLICATE"
    r = client.put(  # its own name in capitals is no clash
        f"{BASE}/products/{other['id']}", json={"name": "DUMMY BETA"}, headers=tokens["admin"]
    )
    assert r.status_code == 200 and r.json()["data"]["name"] == "DUMMY BETA"
    pid = p["id"]
    h = {**tokens["admin"], "If-Match": '"0"'}
    r2 = client.put(f"{BASE}/products/{pid}", json={"mandate": "Value", "manager": None}, headers=h)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["mandate"] == "Value" and r2.json()["data"]["manager"] is None
    assert r2.json()["data"]["dataVersion"] == 1
    stale = client.put(f"{BASE}/products/{pid}", json={"mandate": "x"}, headers=h)
    assert stale.status_code == 409 and stale.json()["errors"][0]["code"] == "VERSION_CONFLICT"
    blank = client.put(f"{BASE}/products/{pid}", json={"name": " "}, headers=tokens["admin"])
    assert blank.status_code == 400 and blank.json()["errors"][0]["code"] == "REQUIRED"
    nulled = client.put(f"{BASE}/products/{pid}", json={"status": None}, headers=tokens["admin"])
    assert nulled.status_code == 400


def test_roles_on_products(client: TestClient, tokens: Tokens) -> None:
    body = {"name": "Dummy Role Fund", "businessLine": "pms", "productType": "pms"}
    for role in ("analyst", "viewer"):
        assert client.post(f"{BASE}/products", json=body, headers=tokens[role]).status_code == 403
    pid = _product(client, tokens)["data"]["id"]
    assert client.get(f"{BASE}/products/{pid}", headers=tokens["viewer"]).status_code == 200
    r = client.put(f"{BASE}/products/{pid}", json={"mandate": "x"}, headers=tokens["analyst"])
    assert r.status_code == 403
    r = client.request("DELETE", f"{BASE}/products/{pid}", json={"reason": "no longer used"},
                       headers=tokens["analyst"])  # fmt: skip
    assert r.status_code == 403
    assert (
        client.get(f"{BASE}/products/{uuid.uuid4()}", headers=tokens["viewer"]).status_code == 404
    )


def test_a_used_product_cannot_be_deleted_and_an_unused_one_can(
    client: TestClient, tokens: Tokens
) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    r = client.request("DELETE", f"{BASE}/products/{pid}", json={"reason": "cleaning up"},
                       headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 409 and r.json()["errors"][0]["code"] == "IN_USE"
    listed = {
        p["id"]: p for p in client.get(f"{BASE}/products", headers=tokens["viewer"]).json()["data"]
    }
    assert listed[pid]["accountCount"] == 1
    assert client.get(f"{BASE}/accounts/{aid}", headers=tokens["viewer"]).json()["data"][
        "productName"
    ]  # the account shows its product
    free = _product(client, tokens, name="Dummy Free")["data"]["id"]
    r = client.request("DELETE", f"{BASE}/products/{free}", json={"reason": "not needed"},
                       headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 200
    assert client.get(f"{BASE}/products/{free}", headers=tokens["viewer"]).status_code == 404
    again = _product(client, tokens, name="Dummy Free")  # the name is free again
    assert again["data"]["name"] == "Dummy Free"


def test_account_product_rules(client: TestClient, tokens: Tokens) -> None:
    h = tokens["analyst"]
    cid, aid = _account(client, tokens, _product(client, tokens)["data"]["id"])
    hid = client.get(f"{BASE}/accounts/{aid}", headers=h).json()["data"]["holderId"]
    body = {"accountCode": "NO-PROD", "holderId": hid, "accountType": "pms", "provider": "X",
            "isAdvised": True}  # fmt: skip
    r = client.post(f"{BASE}/clients/{cid}/accounts", json=body, headers=h)
    assert r.status_code == 400 and r.json()["errors"][0]["field"] == "productId"
    body.update(productId=str(uuid.uuid4()))
    r = client.post(f"{BASE}/clients/{cid}/accounts", json=body, headers=h)
    assert r.status_code == 400 and r.json()["errors"][0]["code"] == "NOT_FOUND"
    # A closed product's account can still be moved to another product.
    other = _product(client, tokens)["data"]["id"]
    v = client.get(f"{BASE}/accounts/{aid}", headers=h).json()["data"]["dataVersion"]
    r = client.put(f"{BASE}/accounts/{aid}", json={"productId": other},
                   headers={**h, "If-Match": f'"{v}"'})  # fmt: skip
    assert r.status_code == 200 and r.json()["data"]["productId"] == other


def test_client_investments(client: TestClient, tokens: Tokens) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    r = _investment(
        client, tokens, aid, pid, committedAmount="1000000.50", subscribedAmount="500000"
    )
    i = r["data"]
    assert i["committedAmount"] == "1000000.5000" and i["productId"] == pid
    assert i["status"] == "active" and i["currency"] == "INR" and i["dataVersion"] == 0
    dup = _investment(client, tokens, aid, pid, expect=409)
    assert dup["errors"][0]["code"] == "DUPLICATE"
    _investment(client, tokens, aid, pid, startDate="2026-04-01")  # another start date is fine
    _investment(client, tokens, aid, pid, expect=400, startDate="2026-04-02", endDate="2026-03-01")
    _investment(client, tokens, aid, pid, expect=422, startDate="2026-05-01", committedAmount="-1")
    _investment(client, tokens, aid, str(uuid.uuid4()), expect=400, startDate="2026-06-01")
    listed = client.get(f"{BASE}/accounts/{aid}/investments", headers=tokens["viewer"]).json()[
        "data"
    ]
    assert [x["startDate"] for x in listed] == ["2026-04-01", "2025-04-01"]
    iid = i["id"]
    h = {**tokens["analyst"], "If-Match": '"0"'}
    redeem = {"status": "redeemed", "endDate": "2026-03-31"}
    r2 = client.put(f"{BASE}/investments/{iid}", json=redeem, headers=h)
    assert r2.status_code == 200, r2.text
    assert r2.json()["data"]["status"] == "redeemed" and r2.json()["data"]["dataVersion"] == 1
    assert (
        client.put(f"{BASE}/investments/{iid}", json={"status": "active"}, headers=h).status_code
        == 409
    )
    bad = client.put(f"{BASE}/investments/{iid}", json={"endDate": "2020-01-01"},
                     headers=tokens["analyst"])  # fmt: skip
    assert bad.status_code == 400
    assert client.put(f"{BASE}/investments/{iid}", json={"productId": pid},
                      headers=tokens["analyst"]).status_code == 422  # fmt: skip
    viewer = client.post(f"{BASE}/accounts/{aid}/investments",
                         json={"productId": pid, "startDate": "2027-01-01"},
                         headers=tokens["viewer"])  # fmt: skip
    assert viewer.status_code == 403


def test_an_account_with_investments_cannot_be_deleted(client: TestClient, tokens: Tokens) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    _investment(client, tokens, aid, pid)
    r = client.request("DELETE", f"{BASE}/accounts/{aid}", json={"reason": "closing it"},
                       headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 409 and r.json()["errors"][0]["code"] == "HAS_INVESTMENTS"


def test_fee_terms_are_effective_dated_and_append_only(client: TestClient, tokens: Tokens) -> None:
    pid = _product(client, tokens)["data"]["id"]
    first = {"feeParty": "product_manager", "managementFeePct": "2", "performanceFeePct": "20",
             "hurdlePct": "10", "highWaterMark": True, "crystallisation": "annual",
             "effectiveFrom": "2025-04-01"}  # fmt: skip
    r = client.post(f"{BASE}/products/{pid}/fee-schedules", json=first, headers=tokens["admin"])
    assert r.status_code == 201, r.text
    row = r.json()["data"]
    assert row["managementFeePct"] == "2.0000" and row["isCurrent"] is True and row["approved"]
    second = {**first, "managementFeePct": "1.5", "effectiveFrom": "2026-04-01"}
    r = client.post(f"{BASE}/products/{pid}/fee-schedules", json=second, headers=tokens["admin"])
    assert r.status_code == 201, r.text
    hist = client.get(f"{BASE}/products/{pid}/fee-schedules", headers=tokens["viewer"]).json()[
        "data"
    ]
    assert [(h["managementFeePct"], h["isCurrent"]) for h in hist] == [
        ("1.5000", True),
        ("2.0000", False),
    ]
    assert hist[1]["effectiveTo"] == "2026-04-01"
    # Not after the current terms started: refused, nothing changes.
    again = {**first, "effectiveFrom": "2026-04-01"}
    r = client.post(f"{BASE}/products/{pid}/fee-schedules", json=again, headers=tokens["admin"])
    assert r.status_code == 409
    # The other party has its own open row.
    crest = {**first, "feeParty": "crest", "effectiveFrom": "2025-04-01"}
    assert client.post(f"{BASE}/products/{pid}/fee-schedules", json=crest,
                       headers=tokens["admin"]).status_code == 201  # fmt: skip
    empty = {"feeParty": "crest", "effectiveFrom": "2027-01-01"}
    assert client.post(f"{BASE}/products/{pid}/fee-schedules", json=empty,
                       headers=tokens["admin"]).status_code == 400  # fmt: skip
    over = {**first, "managementFeePct": "101", "effectiveFrom": "2027-01-01"}
    assert client.post(f"{BASE}/products/{pid}/fee-schedules", json=over,
                       headers=tokens["admin"]).status_code == 422  # fmt: skip
    assert client.post(f"{BASE}/products/{pid}/fee-schedules", json=second,
                       headers=tokens["analyst"]).status_code == 403  # fmt: skip


def test_client_fee_terms_on_an_investment(client: TestClient, tokens: Tokens) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    iid = _investment(client, tokens, aid, pid)["data"]["id"]
    _, other_aid = _account(client, tokens, pid)
    terms = {"investmentId": iid, "feeParty": "crest", "managementFeePct": "1",
             "effectiveFrom": "2025-04-01"}  # fmt: skip
    r = client.post(f"{BASE}/accounts/{aid}/fee-schedules", json=terms, headers=tokens["analyst"])
    assert r.status_code == 201, r.text
    assert (
        r.json()["data"]["scope"] == "client_investment" and r.json()["data"]["approved"] is False
    )
    admin = client.post(f"{BASE}/accounts/{aid}/fee-schedules",
                        json={**terms, "managementFeePct": "0.75", "effectiveFrom": "2026-04-01"},
                        headers=tokens["admin"])  # fmt: skip
    assert admin.json()["data"]["approved"] is True
    rows = client.get(f"{BASE}/accounts/{aid}/fee-schedules", headers=tokens["viewer"]).json()[
        "data"
    ]
    assert [x["managementFeePct"] for x in rows] == ["0.7500", "1.0000"]
    # An investment of another account is refused.
    r = client.post(
        f"{BASE}/accounts/{other_aid}/fee-schedules", json=terms, headers=tokens["analyst"]
    )
    assert r.status_code == 400 and r.json()["errors"][0]["code"] == "NOT_FOUND"
    assert client.post(f"{BASE}/accounts/{aid}/fee-schedules", json=terms,
                       headers=tokens["viewer"]).status_code == 403  # fmt: skip


async def test_the_audit_log_records_products_and_fees(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    iid = _investment(client, tokens, aid, pid)["data"]["id"]
    client.post(f"{BASE}/products/{pid}/fee-schedules",
                json={"feeParty": "crest", "managementFeePct": "1", "effectiveFrom": "2025-04-01"},
                headers=tokens["admin"])  # fmt: skip
    rows = await owner.fetch(
        "SELECT entity_type, event_type, after_state FROM ib_audit_log"
        " WHERE entity_id = ANY($1::uuid[]) OR (entity_type = 'fee_schedule')"
        " ORDER BY id DESC LIMIT 20",
        [uuid.UUID(pid), uuid.UUID(iid)],
    )
    kinds = {(r["entity_type"], r["event_type"]) for r in rows}
    assert {
        ("product", "CREATE"),
        ("client_investment", "CREATE"),
        ("fee_schedule", "FEE_CHANGE"),
    } <= kinds
    fee = next(json.loads(r["after_state"]) for r in rows if r["entity_type"] == "fee_schedule")
    assert fee["scope"] == "product_default" and fee["management_fee_pct"] == "1.0000"


async def test_the_database_refuses_bad_rows(owner: asyncpg.Connection) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_products (name, business_line, product_type)"
            " VALUES ('Bad', 'nope', 'pms')"
        )
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_fee_schedules (scope, scope_id, fee_party, management_fee_pct,"
            " effective_from) VALUES ('product_default', gen_random_uuid(), 'crest', 150,"
            " '2025-01-01')"
        )


def test_an_investment_can_be_deleted_and_then_so_can_its_account_and_product(
    client: TestClient, tokens: Tokens
) -> None:
    pid = _product(client, tokens)["data"]["id"]
    _, aid = _account(client, tokens, pid)
    iid = _investment(client, tokens, aid, pid)["data"]["id"]
    body = {"reason": "added by mistake"}
    assert client.request("DELETE", f"{BASE}/investments/{iid}", json=body,
                          headers=tokens["viewer"]).status_code == 403  # fmt: skip
    stale = client.request("DELETE", f"{BASE}/investments/{iid}", json=body,
                           headers={**tokens["analyst"], "If-Match": '"5"'})  # fmt: skip
    assert stale.status_code == 409
    ok = client.request("DELETE", f"{BASE}/investments/{iid}", json=body,
                        headers={**tokens["analyst"], "If-Match": '"0"'})  # fmt: skip
    assert ok.status_code == 200, ok.text
    assert (
        client.get(f"{BASE}/accounts/{aid}/investments", headers=tokens["viewer"]).json()["data"]
        == []
    )
    gone = client.request(
        "DELETE", f"{BASE}/investments/{iid}", json=body, headers=tokens["analyst"]
    )
    assert gone.status_code == 404
    admin = tokens["admin"]
    assert client.request("DELETE", f"{BASE}/accounts/{aid}", json={"reason": "closing it"},
                          headers=admin).status_code == 200  # fmt: skip
    assert client.request("DELETE", f"{BASE}/products/{pid}", json={"reason": "not needed"},
                          headers=admin).status_code == 200  # fmt: skip
