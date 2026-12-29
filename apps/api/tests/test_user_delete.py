"""Permanent user delete (PLAN.md §5.1): the API rules and the ib_delete_user() database
function, against a real database (ib_test)."""

from __future__ import annotations

import importlib.util
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import create_async_engine

from app.db.bootstrap import connect, params_from_url
from app.db.guards import DatabaseGuardError, check_delete_guard
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db
from tests.test_auth_flow import Seeded, _seed, bearer, login, seed

pytestmark = requires_db

BASE = "/api/v1/intelbook"
MIGRATION = Path(__file__).resolve().parents[1] / "alembic" / "versions"


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(tmp_path, database_url=APP_URL, db_pool_size=3, db_max_overflow=0)
    app = create_app(settings)
    app.state.email_sender.stream = (tmp_path / "mail.txt").open("w", encoding="utf-8")
    app.state.auth.email = app.state.email_sender
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client
    app.state.email_sender.stream.close()


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


def _invite(client: TestClient, token: str, role: str = "viewer") -> dict[str, Any]:
    email = f"invitee-{uuid.uuid4().hex[:10]}@crest.test"
    r = client.post(
        f"{BASE}/admin/users",
        json={"email": email, "fullName": "Dummy Invitee", "role": role},
        headers=bearer(token),
    )
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()["data"]
    return data


def _delete(client: TestClient, token: str, user_id: object, email: str) -> Any:
    return client.post(
        f"{BASE}/admin/users/{user_id}/delete", json={"confirmEmail": email}, headers=bearer(token)
    )


def _listed(client: TestClient, token: str) -> dict[str, dict[str, Any]]:
    rows = client.get(f"{BASE}/admin/users", headers=bearer(token)).json()["data"]
    return {row["id"]: row for row in rows}


async def test_an_invitation_never_accepted_is_deleted_and_audited(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    invitee = _invite(client, token)
    assert invitee["deletable"] is True

    r = _delete(client, token, invitee["id"], invitee["email"].upper())  # case does not matter
    assert r.status_code == 200, r.text
    assert invitee["id"] not in _listed(client, token)
    assert await owner.fetchval("SELECT count(*) FROM ib_users WHERE id = $1", invitee["id"]) == 0
    row = await owner.fetchrow(
        "SELECT user_id, before_state->>'email' AS email FROM ib_audit_log "
        "WHERE event_type = 'USER_DELETE' AND entity_id = $1",
        uuid.UUID(invitee["id"]),
    )
    assert row is not None and row["user_id"] == admin.id and row["email"] == invitee["email"]
    # The address is free again.
    again = client.post(
        f"{BASE}/admin/users",
        json={"email": invitee["email"], "fullName": "Again", "role": "viewer"},
        headers=bearer(token),
    )
    assert again.status_code == 201


def test_the_email_must_be_typed_to_confirm(client: TestClient) -> None:
    token = login(client, seed("admin", mfa=True))
    invitee = _invite(client, token)
    r = _delete(client, token, invitee["id"], "someone-else@crest.test")
    assert r.status_code == 400
    assert invitee["id"] in _listed(client, token)


def test_an_admin_cannot_delete_themself(client: TestClient) -> None:
    admin = seed("admin", mfa=True)
    token = login(client, admin)
    r = _delete(client, token, admin.id, admin.email)
    assert r.status_code == 409
    assert "yourself" in r.json()["message"]


def test_outside_production_a_user_who_signed_in_is_deleted_and_signed_out(
    client: TestClient,
) -> None:
    token = login(client, seed("admin", mfa=True))
    analyst = seed("analyst")
    analyst_token = login(client, analyst)
    assert _listed(client, token)[str(analyst.id)]["deletable"] is True

    assert _delete(client, token, analyst.id, analyst.email).status_code == 200
    assert client.get(f"{BASE}/auth/me", headers=bearer(analyst_token)).status_code == 401


def test_in_production_only_unaccepted_invitations_can_be_deleted(client: TestClient) -> None:
    app: Any = client.app
    app.state.settings = app.state.settings.model_copy(update={"environment": "prod"})
    token = login(client, seed("admin", mfa=True))
    analyst = seed("analyst")
    invitee = _invite(client, token)
    listed = _listed(client, token)
    assert listed[str(analyst.id)]["deletable"] is False
    assert listed[invitee["id"]]["deletable"] is True

    r = _delete(client, token, analyst.id, analyst.email)
    assert r.status_code == 409
    assert "Deactivate" in r.json()["message"]
    assert _delete(client, token, invitee["id"], invitee["email"]).status_code == 200


async def test_deleting_an_admin_needs_a_recent_mfa_code(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    other = await _seed("admin", mfa=True)
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() - interval '13 hours' WHERE user_id = $1",
        admin.id,
    )
    r = _delete(client, token, other.id, other.email)
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_REQUIRED"


def test_unknown_user_and_non_admins(client: TestClient) -> None:
    token = login(client, seed("admin", mfa=True))
    assert _delete(client, token, uuid.uuid4(), "x@crest.test").status_code == 404
    viewer: Seeded = seed("viewer")
    r = _delete(client, login(client, viewer), uuid.uuid4(), "x@crest.test")
    assert r.status_code == 403


async def test_the_function_clears_references_and_sessions(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    token = login(client, await _seed("admin", mfa=True))
    other_admin = await _seed("admin", mfa=True)
    login(client, other_admin)  # leaves a session row
    invited = await _seed("viewer")
    await owner.execute(
        "UPDATE ib_users SET invited_by = $1 WHERE id = $2", other_admin.id, invited.id
    )
    await owner.execute(
        "UPDATE ib_settings SET updated_by = $1 WHERE key = 'upload_max_mb'", other_admin.id
    )

    assert _delete(client, token, other_admin.id, other_admin.email).status_code == 200
    assert await owner.fetchval("SELECT invited_by FROM ib_users WHERE id = $1", invited.id) is None
    assert (
        await owner.fetchval("SELECT updated_by FROM ib_settings WHERE key = 'upload_max_mb'")
        is None
    )
    assert (
        await owner.fetchval("SELECT count(*) FROM ib_sessions WHERE user_id = $1", other_admin.id)
        == 0
    )


async def test_the_function_refuses_the_last_usable_admin_and_the_actor(
    owner: asyncpg.Connection,
) -> None:
    target = await _seed("admin", mfa=True)
    actor = (await _seed("admin")).id  # active, but without MFA: not a usable Admin
    viewer = await _seed("viewer")
    tx = owner.transaction()
    await tx.start()
    try:
        await owner.execute(
            "UPDATE ib_users SET is_active = false WHERE role = 'admin' AND id <> ALL($1::uuid[])",
            [target.id, actor],
        )
        assert (
            await owner.fetchval("SELECT public.ib_delete_user($1, $2)", target.id, actor)
            == "last_admin"
        )
        assert await owner.fetchval("SELECT public.ib_delete_user($1, $1)", target.id) == "self"
        assert (
            await owner.fetchval("SELECT public.ib_delete_user($1, $2)", uuid.uuid4(), actor)
            == "not_found"
        )
        # The acting user must be an active Admin.
        assert (
            await owner.fetchval("SELECT public.ib_delete_user($1, $2)", viewer.id, uuid.uuid4())
            == "not_admin"
        )
        assert (
            await owner.fetchval("SELECT public.ib_delete_user($1, $2)", viewer.id, viewer.id)
            == "self"
        )
    finally:
        await tx.rollback()


async def test_the_function_refuses_users_other_records_point_at(
    owner: asyncpg.Connection,
) -> None:
    actor = await _seed("admin", mfa=True)
    target = await _seed("viewer")
    tx = owner.transaction()
    await tx.start()
    try:
        # Stands in for a Phase 1 table with created_by -> ib_users.
        await owner.execute("CREATE TABLE ib_fk_probe (created_by uuid REFERENCES ib_users(id))")
        await owner.execute("INSERT INTO ib_fk_probe VALUES ($1)", target.id)
        outcome = await owner.fetchval("SELECT public.ib_delete_user($1, $2)", target.id, actor.id)
        assert outcome == "in_use"
        assert await owner.fetchval("SELECT count(*) FROM ib_users WHERE id = $1", target.id) == 1
    finally:
        await tx.rollback()


def _migration() -> Any:
    spec = importlib.util.spec_from_file_location(
        "m0004", MIGRATION / "0004_delete_user_function.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _function_sql(monkeypatch: pytest.MonkeyPatch, environment: str | None) -> str:
    """The CREATE FUNCTION statement 0004 writes when IB_ENVIRONMENT is `environment`
    (None: not set, so the default "dev" applies)."""
    module = _migration()
    settings = SimpleNamespace(
        environment=environment or "dev",
        model_fields_set={"environment"} if environment else set(),
    )
    sql: list[str] = []
    monkeypatch.setattr(module, "get_settings", lambda: settings)
    monkeypatch.setattr(module, "op", SimpleNamespace(execute=sql.append))
    module.upgrade()
    return sql[0]


async def test_in_production_the_database_refuses_anyone_who_accepted(
    owner: asyncpg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    actor = await _seed("admin", mfa=True)
    accepted = await _seed("analyst")
    invitee = await _seed("viewer")
    production_sql = _function_sql(monkeypatch, "prod").replace(
        "CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1
    )
    tx = owner.transaction()
    await tx.start()
    try:
        await owner.execute(production_sql)  # rolled back below
        call = "SELECT public.ib_delete_user($1, $2)"
        assert await owner.fetchval(call, accepted.id, actor.id) == "accepted"
        # A compromised app clearing the hash first is still refused: acceptance is in the
        # append-only audit log.
        await owner.execute("UPDATE ib_users SET password_hash = NULL WHERE id = $1", accepted.id)
        await owner.execute(
            "INSERT INTO ib_audit_log (event_type, entity_type, entity_id, row_hash) "
            "VALUES ('PASSWORD_SET', 'user', $1, '\\x00'::bytea)",
            accepted.id,
        )
        assert await owner.fetchval(call, accepted.id, actor.id) == "accepted"
        await owner.execute("UPDATE ib_users SET password_hash = NULL WHERE id = $1", invitee.id)
        assert await owner.fetchval(call, invitee.id, actor.id) == "deleted"
    finally:
        await tx.rollback()


async def test_ib_app_may_only_execute_the_function(owner: asyncpg.Connection) -> None:
    signature = "public.ib_delete_user(uuid, uuid)"
    assert await owner.fetchval(
        f"SELECT has_function_privilege('ib_app', '{signature}', 'EXECUTE')"
    )
    assert not await owner.fetchval(
        f"SELECT has_function_privilege('public', '{signature}', 'EXECUTE')"
    )
    # Still no DELETE for the app, except on the two calculated tables (PLAN.md §22.5).
    may_delete = await owner.fetch(
        "SELECT c.relname FROM pg_class c WHERE c.relkind = 'r' AND c.relname LIKE 'ib\\_%' "
        "AND has_table_privilege('ib_app', c.oid, 'DELETE') ORDER BY 1"
    )
    assert [r[0] for r in may_delete] == ["ib_performance_cache", "ib_valuation_daily"]
    config = await owner.fetchval("SELECT proconfig FROM pg_proc WHERE proname = 'ib_delete_user'")
    assert config == ['search_path=""']
    assert await owner.fetchval("SELECT prosecdef FROM pg_proc WHERE proname = 'ib_delete_user'")


def test_the_migration_fixes_production_into_the_function(monkeypatch: pytest.MonkeyPatch) -> None:
    # Only an explicit non-production IB_ENVIRONMENT bakes "false"; unset fails safe.
    for environment, expected in (
        ("prod", "true"),
        ("staging", "false"),
        ("test", "false"),
        ("dev", "false"),
        (None, "true"),
    ):
        sql = _function_sql(monkeypatch, environment)
        assert f"production constant boolean := {expected};" in sql


async def test_a_production_api_refuses_a_non_production_delete_function() -> None:
    # The test database's function was created for a non-production environment.
    assert APP_URL
    engine = create_async_engine(APP_URL)
    try:
        with pytest.raises(DatabaseGuardError):
            await check_delete_guard(engine)
    finally:
        await engine.dispose()
