"""Shared helpers for tests that need a real PostgreSQL database (ib_test).

URLs come from the environment or apps/api/.env:
  IB_TEST_DATABASE_URL            ib_app on ib_test
  IB_TEST_DATABASE_MIGRATION_URL  ib_owner on ib_test
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from dotenv import dotenv_values

API_ROOT = Path(__file__).resolve().parent.parent
_file_env = dotenv_values(API_ROOT / ".env") if (API_ROOT / ".env").exists() else {}


def _env(name: str) -> str | None:
    return os.environ.get(name) or _file_env.get(name)


APP_URL = _env("IB_TEST_DATABASE_URL")
OWNER_URL = _env("IB_TEST_DATABASE_MIGRATION_URL")

requires_db = pytest.mark.skipif(
    not (APP_URL and OWNER_URL),
    reason="IB_TEST_DATABASE_URL / IB_TEST_DATABASE_MIGRATION_URL not set",
)


def alembic_config() -> Config:
    cfg = Config(str(API_ROOT / "alembic.ini"))
    cfg.attributes["url"] = OWNER_URL
    return cfg


def rebuild_schema() -> None:
    """Drop every ib_ table through the migrations and build them again."""
    cfg = alembic_config()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
