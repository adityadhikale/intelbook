"""Database pieces that need no running database."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.db.bootstrap import BootstrapError, bootstrap, params_from_url
from main import create_app
from tests.conftest import make_settings

API_ROOT = Path(__file__).resolve().parent.parent
GOOD_A = "A" * 30
GOOD_B = "B" * 30


def test_params_from_url_reads_pooler_user_and_ssl() -> None:
    p = params_from_url(
        "postgresql+asyncpg://postgres.abc:pw@aws-1-ap-south-1.pooler.supabase.com:5432/postgres?ssl=require"
    )
    assert (p.host, p.port, p.user, p.database, p.ssl) == (
        "aws-1-ap-south-1.pooler.supabase.com",
        5432,
        "postgres.abc",
        "postgres",
        "require",
    )
    assert p.for_database("ib_test").database == "ib_test"


@pytest.mark.parametrize(
    ("owner", "app", "databases", "message"),
    [
        ("short", GOOD_B, ["postgres"], "IB_OWNER_PASSWORD"),
        (GOOD_A, "has'quote" + "x" * 24, ["postgres"], "IB_APP_PASSWORD"),
        (GOOD_A, GOOD_A, ["postgres"], "must differ"),
        (GOOD_A, GOOD_B, ["bad;name"], "Invalid identifier"),
    ],
)
async def test_bootstrap_rejects_unsafe_input_before_connecting(
    owner: str, app: str, databases: list[str], message: str
) -> None:
    # The URL points nowhere: validation must fail before any connection is tried.
    with pytest.raises(BootstrapError, match=message):
        await bootstrap("postgresql://postgres:x@127.0.0.1:1/postgres", owner, app, databases)


def _offline_sql() -> str:
    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.attributes["url"] = "postgresql+asyncpg://ib_owner:x@localhost/ib_test"
    buffer = io.StringIO()
    cfg.output_buffer = buffer
    command.upgrade(cfg, "head", sql=True)
    return buffer.getvalue()


def test_baseline_migration_renders_expected_sql() -> None:
    sql = _offline_sql()
    for table in ("ib_users", "ib_sessions", "ib_audit_log", "ib_settings"):
        assert f"CREATE TABLE {table}" in sql
        assert f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY" in sql
    assert "CREATE TABLE ib_alembic_version" in sql
    assert "BEFORE UPDATE OR DELETE ON ib_audit_log" in sql
    assert "BEFORE TRUNCATE ON ib_audit_log" in sql
    assert "GRANT SELECT, INSERT ON ib_audit_log TO ib_app" in sql
    # ib_app gets DELETE on the two calculated tables only (PLAN.md §8).
    grants = [line for line in sql.splitlines() if line.startswith("GRANT") and "ib_app" in line]
    assert [line for line in grants if "DELETE" in line] == [
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO ib_app;"
        for table in ("ib_valuation_daily", "ib_performance_cache")
    ]
    assert "qty_price_tolerance_pct" in sql


def test_readiness_reports_503_when_database_is_unreachable(tmp_path: Path) -> None:
    settings = make_settings(
        tmp_path, database_url="postgresql+asyncpg://ib_app:x@127.0.0.1:1/postgres"
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        response = client.get("/api/v1/intelbook/health/ready")
    assert response.status_code == 503
    body = response.json()
    assert body["isSuccess"] is False
    assert body["message"] == "Not ready."
    assert "127.0.0.1" not in response.text


def test_readiness_ok_without_database_in_unit_tests(client: TestClient) -> None:
    assert client.get("/api/v1/intelbook/health/ready").status_code == 200
