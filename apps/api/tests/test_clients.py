"""Clients and business lines (PLAN.md v1.6 M2, §16, §17.2, §22.5) against a real database.

Synthetic data only.
"""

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
PMS_INDIVIDUAL = [{"businessLine": "pms", "category": "individual"}]


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture(scope="module")
def client(tmp_path_factory: pytest.TempPathFactory) -> Iterator[TestClient]:
    settings = make_settings(
        tmp_path_factory.mktemp("clients"), database_url=APP_URL, db_pool_size=3,
        db_max_overflow=0,
    )  # fmt: skip
    with TestClient(create_app(settings), base_url="https://testserver") as test_client:
        yield test_client


@pytest.fixture(scope="module")
def users() -> dict[str, Seeded]:
    return {"admin": seed("admin", mfa=True), "analyst": seed("analyst"), "viewer": seed("viewer")}


@pytest.fixture(scope="module")
def tokens(client: TestClient, users: dict[str, Seeded]) -> dict[str, dict[str, str]]:
    # One sign-in per user for the module: a TOTP code works only once.
    return {role: bearer(login(client, user)) for role, user in users.items()}


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


def _create(
    client: TestClient, headers: dict[str, str], expect: int = 201, **fields: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": f"Dummy Family {uuid.uuid4().hex[:6]}",
        "clientType": "family",
        "businessLines": PMS_INDIVIDUAL,
    }
    body.update(fields)
    r = client.post(f"{BASE}/clients", json=body, headers=headers)
    assert r.status_code == expect, r.text
    result: dict[str, Any] = r.json()
    return result["data"] if expect == 201 else result


async def _audit(owner: asyncpg.Connection, client_id: str) -> list[dict[str, Any]]:
    rows = await owner.fetch(
        "SELECT event_type, reason, client_id, user_id, before_state, after_state "
        "FROM ib_audit_log WHERE entity_type = 'client' AND entity_id = $1 ORDER BY id",
        uuid.UUID(client_id),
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
    assert client.get(f"{BASE}/clients").status_code == 401
    assert client.get(f"{BASE}/clients/{some}").status_code == 401
    assert client.post(f"{BASE}/clients", json={}).status_code == 401


def test_viewer_reads_but_cannot_change(client: TestClient, tokens: dict[str, Any]) -> None:
    created = _create(client, tokens["analyst"])
    viewer = tokens["viewer"]
    assert client.get(f"{BASE}/clients", headers=viewer).status_code == 200
    assert client.get(f"{BASE}/clients/{created['id']}", headers=viewer).status_code == 200
    assert _create(client, viewer, expect=403)["isSuccess"] is False
    r = client.put(f"{BASE}/clients/{created['id']}", json={"name": "X"}, headers=viewer)
    assert r.status_code == 403


def test_only_an_admin_deletes(client: TestClient, tokens: dict[str, Any]) -> None:
    created = _create(client, tokens["analyst"])
    for role in ("viewer", "analyst"):
        r = client.request(
            "DELETE", f"{BASE}/clients/{created['id']}", json={"reason": "Test reason"},
            headers=tokens[role],
        )  # fmt: skip
        assert r.status_code == 403, role


# --- Create --------------------------------------------------------------------------------


async def test_create_gives_the_next_client_id_and_is_audited(
    client: TestClient, tokens: dict[str, Any], users: dict[str, Seeded], owner: asyncpg.Connection
) -> None:
    first = _create(client, tokens["analyst"])
    second = _create(client, tokens["analyst"])
    assert first["clientCode"].startswith("CCL-") and len(first["clientCode"]) == 10
    assert int(second["clientCode"][4:]) == int(first["clientCode"][4:]) + 1
    assert first["status"] == "prospect"
    assert first["dataVersion"] == 0
    assert first["businessLines"] == [{"businessLine": "pms", "category": "individual"}]
    rows = await _audit(owner, first["id"])
    assert [r["event_type"] for r in rows] == ["CREATE"]
    assert str(rows[0]["client_id"]) == first["id"]
    assert rows[0]["user_id"] == users["analyst"].id


def test_an_entered_client_id_is_kept_and_does_not_move_the_numbering(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    entered = _create(client, tokens["analyst"], clientCode="ccl-500000")
    assert entered["clientCode"] == "CCL-500000"
    following = _create(client, tokens["analyst"])["clientCode"]
    assert int(following[4:]) < 500000  # the lowest number never given, not 500001
    dup = _create(client, tokens["analyst"], expect=409, clientCode="CCL-500000")
    assert dup["errors"][0]["code"] == "DUPLICATE"
    for bad in ("CR-0001", "CCL-12", "CCL-1234567", "ABC-000001"):
        assert (
            _create(client, tokens["analyst"], expect=400, clientCode=bad)["errors"][0]["field"]
            == "clientCode"
        )


async def test_the_next_client_id_fills_the_lowest_gap(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    taken = {r["client_code"] for r in await owner.fetch("SELECT client_code FROM ib_clients")}
    expected = next(n for n in range(1, 1_000_000) if f"CCL-{n:06d}" not in taken)
    assert _create(client, tokens["analyst"])["clientCode"] == f"CCL-{expected:06d}"


def test_onboarding_date_cannot_be_in_the_future(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    future = (date.today() + timedelta(days=3)).isoformat()
    r = _create(client, tokens["analyst"], expect=400, onboardingDate=future)
    assert r["errors"][0]["field"] == "onboardingDate"
    created = _create(client, tokens["analyst"], onboardingDate="2026-04-01")
    url = f"{BASE}/clients/{created['id']}"
    assert client.put(url, json={"onboardingDate": future},
                      headers=tokens["analyst"]).status_code == 400  # fmt: skip


@pytest.mark.parametrize(
    ("lines", "status"),
    [
        ([], 422),
        ([{"businessLine": "ria", "category": "nri"}], 400),
        ([{"businessLine": "ria"}], 400),
        ([{"businessLine": "outer_pms", "category": "individual"}], 400),
        ([{"businessLine": "pms", "category": "nri"}, {"businessLine": "pms", "category": "nri"}],
         400),
        ([{"businessLine": "wealth", "category": "individual"}], 422),
    ],
)  # fmt: skip
def test_business_line_rules(
    client: TestClient, tokens: dict[str, Any], lines: list[Any], status: int
) -> None:
    _create(client, tokens["analyst"], expect=status, businessLines=lines)


def test_a_client_can_be_in_every_line_at_once(client: TestClient, tokens: dict[str, Any]) -> None:
    created = _create(
        client, tokens["analyst"],
        businessLines=[
            {"businessLine": "outer_pms"},
            {"businessLine": "ria", "category": "non_individual"},
            {"businessLine": "pms", "category": "nri"},
        ],
    )  # fmt: skip
    assert created["businessLines"] == [
        {"businessLine": "ria", "category": "non_individual"},
        {"businessLine": "pms", "category": "nri"},
        {"businessLine": "outer_pms", "category": None},
    ]


def test_relationship_manager_must_be_an_active_user(
    client: TestClient, tokens: dict[str, Any], users: dict[str, Seeded]
) -> None:
    created = _create(client, tokens["analyst"], relationshipManagerId=str(users["viewer"].id))
    assert created["relationshipManager"]["id"] == str(users["viewer"].id)
    inactive = seed("analyst", active=False)
    for rm in (inactive.id, uuid.uuid4()):
        r = _create(client, tokens["analyst"], expect=400, relationshipManagerId=str(rm))
        assert r["errors"][0]["field"] == "relationshipManagerId"


def test_unknown_fields_are_refused(client: TestClient, tokens: dict[str, Any]) -> None:
    _create(client, tokens["analyst"], expect=422, isDeleted=True)


# --- Update --------------------------------------------------------------------------------


async def test_update_checks_the_version_and_is_audited(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    created = _create(client, tokens["analyst"], notes="First note")
    url = f"{BASE}/clients/{created['id']}"
    stale = client.put(
        url, json={"status": "active"}, headers={**tokens["analyst"], "If-Match": "5"}
    )
    assert stale.status_code == 409
    assert stale.json()["errors"][0]["code"] == "VERSION_CONFLICT"

    r = client.put(
        url, json={"status": "active", "notes": None},
        headers={**tokens["analyst"], "If-Match": '"0"'},
    )  # fmt: skip
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert (data["status"], data["notes"], data["dataVersion"]) == ("active", None, 1)

    # Nothing changed: no new version and no audit row.
    same = client.put(url, json={"status": "active"}, headers=tokens["analyst"])
    assert same.json()["data"]["dataVersion"] == 1
    rows = await _audit(owner, created["id"])
    assert [r["event_type"] for r in rows] == ["CREATE", "UPDATE"]
    assert rows[1]["before_state"]["status"] == "prospect"
    assert rows[1]["after_state"]["status"] == "active"


async def test_business_lines_are_replaced_and_old_ones_kept_as_deleted(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    created = _create(
        client, tokens["analyst"],
        businessLines=[{"businessLine": "ria", "category": "individual"},
                       {"businessLine": "outer_pms"}],
    )  # fmt: skip
    url = f"{BASE}/clients/{created['id']}"
    wanted = [
        {"businessLine": "ria", "category": "non_individual"},
        {"businessLine": "pms", "category": "individual"},
    ]
    r = client.put(url, json={"businessLines": wanted}, headers=tokens["analyst"])
    assert r.status_code == 200, r.text
    assert r.json()["data"]["businessLines"] == wanted
    assert r.json()["data"]["dataVersion"] == 1
    stored = await owner.fetch(
        "SELECT business_line, category, is_deleted, deleted_reason "
        "FROM ib_client_business_lines WHERE client_id = $1",
        uuid.UUID(created["id"]),
    )
    live = {(s["business_line"], s["category"]) for s in stored if not s["is_deleted"]}
    assert live == {("ria", "non_individual"), ("pms", "individual")}
    assert [s["business_line"] for s in stored if s["is_deleted"]] == ["outer_pms"]
    rows = await _audit(owner, created["id"])
    assert rows[-1]["before_state"]["business_lines"] == {"ria": "individual", "outer_pms": None}
    assert rows[-1]["after_state"]["business_lines"] == {
        "ria": "non_individual",
        "pms": "individual",
    }

    for bad in ([], None):
        r = client.put(url, json={"businessLines": bad}, headers=tokens["analyst"])
        assert r.status_code in (400, 422), bad


def test_required_fields_cannot_be_cleared_and_the_id_cannot_change(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    created = _create(client, tokens["analyst"])
    url = f"{BASE}/clients/{created['id']}"
    r = client.put(url, json={"clientType": None}, headers=tokens["analyst"])
    assert (r.status_code, r.json()["errors"][0]["field"]) == (400, "clientType")
    assert client.put(url, json={"name": None}, headers=tokens["analyst"]).status_code == 400
    for bad in (b"\xb2", b"abc", b"-1"):  # \xb2 is "²", a digit to str.isdigit()
        r = client.put(
            url, json={"status": "active"}, headers={**tokens["analyst"], "If-Match": bad}
        )
        assert r.status_code == 400, bad
    assert client.put(url, json={"name": "   "}, headers=tokens["analyst"]).status_code == 400
    r = client.put(url, json={"clientCode": "CCL-999999"}, headers=tokens["analyst"])
    assert r.status_code == 422
    assert client.put(f"{BASE}/clients/{uuid.uuid4()}", json={"name": "X"},
                      headers=tokens["analyst"]).status_code == 404  # fmt: skip


# --- List ----------------------------------------------------------------------------------


def test_list_searches_filters_and_pages(client: TestClient, tokens: dict[str, Any]) -> None:
    tag = uuid.uuid4().hex[:8]
    made = [
        _create(client, tokens["analyst"], name=f"Searchable {tag} {i}", status="active")
        for i in range(3)
    ]
    _create(client, tokens["analyst"], name=f"Searchable {tag} ria",
            businessLines=[{"businessLine": "ria", "category": "individual"}])  # fmt: skip
    get = lambda **p: client.get(f"{BASE}/clients", params=p, headers=tokens["viewer"])  # noqa: E731

    r = get(q=tag, status="active", page_size=2, sort="-name")
    body = r.json()
    assert body["meta"] == {"page": 1, "pageSize": 2, "total": 3}
    assert [c["name"] for c in body["data"]] == [f"Searchable {tag} 2", f"Searchable {tag} 1"]
    assert get(q=made[0]["clientCode"]).json()["data"][0]["id"] == made[0]["id"]
    assert get(q=tag, business_line="ria").json()["meta"]["total"] == 1
    assert get(q="%").json()["meta"]["total"] == 0  # wildcards are matched literally
    assert get(sort="password_hash").status_code == 400
    assert get(page_size=500).status_code == 422


# --- Delete --------------------------------------------------------------------------------


async def test_admin_soft_deletes_with_a_reason(
    client: TestClient, tokens: dict[str, Any], owner: asyncpg.Connection
) -> None:
    created = _create(client, tokens["analyst"])
    url = f"{BASE}/clients/{created['id']}"
    admin = tokens["admin"]
    assert client.request("DELETE", url, json={}, headers=admin).status_code == 422
    r = client.request("DELETE", url, json={"reason": "Duplicate entry"}, headers=admin)
    assert r.status_code == 200, r.text

    assert client.get(url, headers=admin).status_code == 404
    listed = client.get(f"{BASE}/clients", params={"q": created["clientCode"]}, headers=admin)
    assert listed.json()["meta"]["total"] == 0
    row = await owner.fetchrow(
        "SELECT is_deleted, deleted_reason, deleted_by FROM ib_clients WHERE id = $1",
        uuid.UUID(created["id"]),
    )
    assert row["is_deleted"] and row["deleted_reason"] == "Duplicate entry"
    audit = await _audit(owner, created["id"])
    assert (audit[-1]["event_type"], audit[-1]["reason"]) == ("DELETE", "Duplicate entry")
    # The Client ID stays reserved.
    _create(client, tokens["analyst"], expect=409, clientCode=created["clientCode"])


# --- Database rules ------------------------------------------------------------------------


async def test_the_app_role_cannot_delete_client_rows(tokens: dict[str, Any]) -> None:
    assert APP_URL
    conn = await connect(params_from_url(APP_URL))
    try:
        for table in ("ib_clients", "ib_client_business_lines"):
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(f"DELETE FROM {table}")  # noqa: S608
    finally:
        await conn.close()


async def test_the_database_refuses_a_category_that_does_not_fit_the_line(
    owner: asyncpg.Connection, client: TestClient, tokens: dict[str, Any]
) -> None:
    created = _create(client, tokens["analyst"])
    with pytest.raises(asyncpg.CheckViolationError):
        await owner.execute(
            "INSERT INTO ib_client_business_lines (client_id, business_line, category) "
            "VALUES ($1, 'ria', 'nri')",
            uuid.UUID(created["id"]),
        )
    with pytest.raises(asyncpg.UniqueViolationError):
        await owner.execute(
            "INSERT INTO ib_client_business_lines (client_id, business_line, category) "
            "VALUES ($1, 'pms', 'nri')",
            uuid.UUID(created["id"]),
        )


def test_a_relationship_manager_cannot_be_permanently_deleted(
    client: TestClient, tokens: dict[str, Any]
) -> None:
    rm = seed("viewer")
    _create(client, tokens["analyst"], relationshipManagerId=str(rm.id))
    r = client.post(
        f"{BASE}/admin/users/{rm.id}/delete", json={"confirmEmail": rm.email},
        headers=tokens["admin"],
    )  # fmt: skip
    assert r.status_code == 409
    assert "Deactivate" in r.json()["message"]


def test_relationship_manager_choices_are_active_users_for_writers(
    client: TestClient, tokens: dict[str, Any], users: dict[str, Seeded]
) -> None:
    url = f"{BASE}/clients/relationship-managers"
    assert client.get(url, headers=tokens["viewer"]).status_code == 403
    r = client.get(url, headers=tokens["analyst"])
    assert r.status_code == 200
    people = r.json()["data"]
    assert {"id", "fullName"} == set(people[0])
    ids = {p["id"] for p in people}
    assert str(users["viewer"].id) in ids
