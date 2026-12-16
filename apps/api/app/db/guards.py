"""Checks the API runs against its database before serving (PLAN.md §5.1, §22.5)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

PRODUCTION_MARK = "production constant boolean := true;"


class DatabaseGuardError(RuntimeError):
    pass


async def check_delete_guard(engine: AsyncEngine) -> None:
    """In production, refuse to start unless ib_delete_user() was created as production.

    Migration 0004 fixes that fact into the function when it runs. A migration run against
    the production database with a non-production IB_ENVIRONMENT (a laptop's .env, a cloned
    staging database) would leave the database allowing deletes of accepted users; this
    stops the API before it serves anyone."""
    async with engine.connect() as conn:
        definition = (
            await conn.execute(
                text(
                    "SELECT pg_get_functiondef(p.oid) FROM pg_proc p "
                    "JOIN pg_namespace n ON n.oid = p.pronamespace "
                    "WHERE n.nspname = 'public' AND p.proname = 'ib_delete_user'"
                )
            )
        ).scalar_one_or_none()
    if definition is None or PRODUCTION_MARK not in definition:
        raise DatabaseGuardError(
            "ib_delete_user() in this database was not created for production. Re-create it "
            "by running migration 0004 with IB_ENVIRONMENT=prod before starting the API."
        )
