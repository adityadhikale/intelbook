"""Baseline schema against a real PostgreSQL database (ib_test).

Needs IB_TEST_DATABASE_URL (ib_app) and IB_TEST_DATABASE_MIGRATION_URL (ib_owner), from the
environment or apps/api/.env, and roles created by `python -m app.cli bootstrap-db`.
Skipped when they are not set. The schema is rebuilt from scratch for each run.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from fastapi.testclient import TestClient

from app.db.bootstrap import connect, params_from_url
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, alembic_config, rebuild_schema, requires_db

pytestmark = requires_db

IB_TABLES = (
    "ib_users",
    "ib_sessions",
    "ib_audit_log",
    "ib_settings",
    "ib_template_versions",
    "ib_reports",
    "ib_clients",
    "ib_client_business_lines",
    "ib_holders",
    "ib_products",
    "ib_product_navs",
    "ib_client_investments",
    "ib_fee_schedules",
    "ib_instruments",
    "ib_instrument_aliases",
    "ib_uploads",
    "ib_upload_issues",
    "ib_upload_batches",
    "ib_upload_changes",
    "ib_snapshots",
    "ib_review_notes",
    "ib_action_items",
    "ib_allocation_plans",
    "ib_allocation_plan_lines",
    "ib_data_requests",
    "ib_reconciliation_notes",
    "ib_client_views",
    "ib_firm_views",
    "ib_holding_lines",
    "ib_pms_statement_summaries",
    "ib_cash_flows",
    "ib_accounts",
    "ib_jobs",
    "ib_prices",
    "ib_fx_rates",
    "ib_benchmarks",
    "ib_benchmark_values",
    "ib_market_data_runs",
    "ib_market_holidays",
    "ib_valuation_daily",
    "ib_performance_cache",
    "ib_alembic_version",
)


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture
async def app_db() -> AsyncIterator[asyncpg.Connection]:
    assert APP_URL
    conn = await connect(params_from_url(APP_URL))
    yield conn
    await conn.close()


@pytest.fixture
async def owner_db() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


def _email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@crest.test"


async def test_settings_are_seeded(app_db: asyncpg.Connection) -> None:
    rows = await app_db.fetch("SELECT key, value::text AS value FROM ib_settings")
    values = {r["key"]: r["value"] for r in rows}
    assert len(values) == 20
    assert values["qty_price_tolerance_pct"] == "1.0"
    assert values["idle_timeout_minutes"] == "120"
    assert values["client_access_restriction_enabled"] == "false"


async def test_app_role_reads_and_writes_users_but_cannot_delete(
    app_db: asyncpg.Connection,
) -> None:
    email = _email()
    user_id = await app_db.fetchval(
        "INSERT INTO ib_users (email, full_name, role) VALUES ($1, 'Test User', 'analyst') "
        "RETURNING id",
        email,
    )
    # citext: email matching ignores case.
    assert await app_db.fetchval("SELECT id FROM ib_users WHERE email = $1", email.upper()) == (
        user_id
    )
    await app_db.execute("UPDATE ib_users SET full_name = 'Renamed' WHERE id = $1", user_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute("DELETE FROM ib_users WHERE id = $1", user_id)


async def test_users_reject_unknown_roles_and_duplicate_emails(
    app_db: asyncpg.Connection,
) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await app_db.execute(
            "INSERT INTO ib_users (email, full_name, role) VALUES ($1, 'X', 'owner')", _email()
        )
    email = _email()
    await app_db.execute(
        "INSERT INTO ib_users (email, full_name, role) VALUES ($1, 'X', 'viewer')", email
    )
    with pytest.raises(asyncpg.UniqueViolationError):
        await app_db.execute(
            "INSERT INTO ib_users (email, full_name, role) VALUES ($1, 'X', 'viewer')",
            email.upper(),
        )


async def test_audit_log_is_append_only_for_every_role(
    app_db: asyncpg.Connection, owner_db: asyncpg.Connection
) -> None:
    row_id = await app_db.fetchval(
        "INSERT INTO ib_audit_log (event_type, entity_type, row_hash) "
        "VALUES ('test.event', 'test', '\\x00') RETURNING id"
    )
    assert await app_db.fetchval("SELECT count(*) FROM ib_audit_log WHERE id = $1", row_id) == 1

    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute("UPDATE ib_audit_log SET reason = 'x' WHERE id = $1", row_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_db.execute("DELETE FROM ib_audit_log WHERE id = $1", row_id)

    # Even the table owner is stopped by the trigger.
    for sql in (
        "UPDATE ib_audit_log SET reason = 'x' WHERE id = $1",
        "DELETE FROM ib_audit_log WHERE id = $1",
    ):
        with pytest.raises(asyncpg.InsufficientPrivilegeError, match="append-only"):
            await owner_db.execute(sql, row_id)
    with pytest.raises(asyncpg.InsufficientPrivilegeError, match="append-only"):
        await owner_db.execute("TRUNCATE ib_audit_log")
    assert await owner_db.fetchval("SELECT count(*) FROM ib_audit_log WHERE id = $1", row_id) == 1


async def test_row_level_security_is_on_for_every_ib_table(owner_db: asyncpg.Connection) -> None:
    rows = await owner_db.fetch(
        "SELECT relname, relrowsecurity FROM pg_class "
        "WHERE relkind = 'r' AND relname LIKE 'ib\\_%' AND relnamespace = 'public'::regnamespace"
    )
    assert {r["relname"] for r in rows} == set(IB_TABLES)
    assert all(r["relrowsecurity"] for r in rows)


async def test_only_ib_roles_hold_table_grants(owner_db: asyncpg.Connection) -> None:
    rows = await owner_db.fetch(
        "SELECT DISTINCT table_name, grantee, privilege_type "
        "FROM information_schema.role_table_grants "
        "WHERE table_schema = 'public' AND table_name LIKE 'ib\\_%'"
    )
    grantees = {r["grantee"] for r in rows}
    assert grantees <= {"ib_owner", "ib_app"}
    app_grants = {(r["table_name"], r["privilege_type"]) for r in rows if r["grantee"] == "ib_app"}
    assert not any(priv == "TRUNCATE" for _, priv in app_grants)
    # Only what is calculated may be deleted (PLAN.md §8).
    assert {table for table, priv in app_grants if priv == "DELETE"} == {
        "ib_valuation_daily", "ib_performance_cache",
    }  # fmt: skip
    assert not any(table == "ib_alembic_version" for table, _ in app_grants)


async def test_audit_trigger_function_has_a_fixed_search_path(
    owner_db: asyncpg.Connection,
) -> None:
    config = await owner_db.fetchval(
        "SELECT proconfig FROM pg_proc WHERE proname = 'deny_audit_mutation'"
    )
    assert config == ['search_path=""']


def test_models_match_the_migrations() -> None:
    command.check(alembic_config())


def test_readiness_is_ok_with_a_database(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, database_url=APP_URL)
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/intelbook/health/ready")
    assert response.status_code == 200


def test_baseline_downgrades_and_upgrades_cleanly() -> None:
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
