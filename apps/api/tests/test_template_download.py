"""Template downloads against a real database. Synthetic data only."""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator, Iterator
from io import BytesIO
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from app.core.config import get_settings
from app.db.bootstrap import connect, params_from_url
from app.template.reader import read_workbook
from app.template.spec import load_spec
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db
from tests.test_auth_flow import Seeded, bearer, login, seed

pytestmark = requires_db

BASE = "/api/v1/intelbook"
Tokens = dict[str, dict[str, str]]


def loader(version: str):  # type: ignore[no-untyped-def]
    return load_spec(get_settings().template_spec_dir, version)


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("tpl"), database_url=APP_URL, db_pool_size=3, db_max_overflow=0
    )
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


def _client_with_data(client: TestClient, tokens: Tokens) -> tuple[str, str]:
    h = tokens["analyst"]
    body: dict[str, Any] = {
        "name": "Dummy Family", "clientType": "family",
        "businessLines": [{"businessLine": "pms", "category": "individual"}],
    }  # fmt: skip
    created = client.post(f"{BASE}/clients", json=body, headers=h).json()["data"]
    cid = created["id"]
    hid = client.post(
        f"{BASE}/clients/{cid}/holders",
        json={"holderCode": "SHAH", "name": "Dummy Holder", "holderType": "individual",
              "pan": "ABCPE1234F", "dateOfBirth": "1980-03-31"},
        headers=h,
    ).json()["data"]["id"]  # fmt: skip
    pid = client.get(f"{BASE}/products", headers=h).json()["data"][1]["id"]
    acct = client.post(
        f"{BASE}/clients/{cid}/accounts",
        json={"accountCode": "SHAH-PMS", "holderId": hid, "accountType": "pms",
              "provider": "Dummy PMS", "isAdvised": True, "productId": pid, "sleeve": "PMS"},
        headers=h,
    ).json()["data"]["id"]  # fmt: skip
    inv = client.post(
        f"{BASE}/accounts/{acct}/investments",
        json={"productId": pid, "startDate": "2025-04-01", "committedAmount": "5000000.5"},
        headers=h,
    ).json()["data"]["id"]  # fmt: skip
    terms = {"investmentId": inv, "feeParty": "product_manager", "managementFeePct": "1.25",
             "operationFeePct": "0.5", "effectiveFrom": "2025-04-01"}  # fmt: skip
    assert (
        client.post(f"{BASE}/accounts/{acct}/fee-schedules", json=terms, headers=h).status_code
        == 201
    )
    crest = {**terms, "feeParty": "crest", "managementFeePct": "0.75"}
    assert (
        client.post(f"{BASE}/accounts/{acct}/fee-schedules", json=crest, headers=h).status_code
        == 201
    )
    return str(cid), created["clientCode"]


def test_a_blank_download_for_a_new_client(client: TestClient, tokens: Tokens) -> None:
    r = client.get(f"{BASE}/template", headers=tokens["analyst"])
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="IntelBook_' in r.headers["content-disposition"]
    assert r.headers["content-disposition"].endswith('_blank.xlsx"')
    assert r.headers["cache-control"] == "no-store"
    wb = load_workbook(BytesIO(r.content))
    assert wb.properties.creator == "CREST"


def test_a_viewer_cannot_download(client: TestClient, tokens: Tokens) -> None:
    assert client.get(f"{BASE}/template", headers=tokens["viewer"]).status_code == 403
    assert client.get(f"{BASE}/template").status_code == 401


def test_a_prefilled_download_reads_back_as_the_data_in_the_database(
    client: TestClient, tokens: Tokens
) -> None:
    cid, code = _client_with_data(client, tokens)
    r = client.get(f"{BASE}/clients/{cid}/template", params={"mode": "current"},
                   headers=tokens["analyst"])  # fmt: skip
    assert r.status_code == 200, r.text
    assert r.headers["content-disposition"].endswith('_current.xlsx"')
    assert code in r.headers["content-disposition"]
    result = read_workbook(r.content, loader)
    assert result.structure_ok, [i.message for i in result.errors]
    assert result.errors == []
    assert result.meta["mode"] == "current" and result.meta["client_code"] == code
    client_row = result.sheets["Client"][0].values
    assert client_row["name"] == "Dummy Family" and client_row["client_type"] == "family"
    holder = result.sheets["Holders"][0].values
    assert holder["holder_code"] == "SHAH" and holder["holder_type"] == "individual"
    assert holder["pan"] == "XXXXXX234F"  # masked; the PAN never leaves the database
    assert "ABCPE1234F" not in json.dumps({"x": r.content.hex()}) and b"ABCPE1234F" not in r.content
    assert holder["date_of_birth"].isoformat() == "1980-03-31"
    account = result.sheets["Accounts"][0].values
    assert account["account_code"] == "SHAH-PMS" and account["holder_code"] == "SHAH"
    assert account["account_type"] == "pms" and account["is_advised"] is True
    line = result.sheets["Products & Fees"][0].values
    assert line["account_code"] == "SHAH-PMS"
    assert str(line["committed_amount"]) == "5000000.5"
    assert str(line["management_fee_pct"]) == "1.25" and str(line["crest_fee_pct"]) == "0.75"
    assert result.meta["data_version"] == "0"


def test_a_next_update_download_has_the_same_master_data(
    client: TestClient, tokens: Tokens
) -> None:
    cid, _ = _client_with_data(client, tokens)
    r = client.get(f"{BASE}/clients/{cid}/template", params={"mode": "next"},
                   headers=tokens["admin"])  # fmt: skip
    assert r.status_code == 200
    result = read_workbook(r.content, loader)
    assert result.meta["mode"] == "next"
    assert len(result.sheets["Accounts"]) == 1


async def test_a_download_of_client_data_is_audited(
    client: TestClient, tokens: Tokens, owner: asyncpg.Connection
) -> None:
    cid, _ = _client_with_data(client, tokens)
    client.get(
        f"{BASE}/clients/{cid}/template", params={"mode": "current"}, headers=tokens["analyst"]
    )
    row = await owner.fetchrow(
        "SELECT after_state FROM ib_audit_log"
        " WHERE event_type = 'TEMPLATE_EXPORT' AND client_id = $1",
        uuid.UUID(cid),
    )
    assert row is not None and json.loads(row["after_state"])["mode"] == "current"


def test_an_unknown_client_is_404(client: TestClient, tokens: Tokens) -> None:
    r = client.get(f"{BASE}/clients/{uuid.uuid4()}/template", headers=tokens["analyst"])
    assert r.status_code == 404
