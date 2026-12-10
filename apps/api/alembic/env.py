"""Alembic environment: async, runs as ib_owner, version table ib_alembic_version."""

from __future__ import annotations

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

import app.models  # noqa: F401 - registers every model on Base.metadata
from app.core.config import get_settings
from app.db.base import Base

VERSION_TABLE = "ib_alembic_version"
target_metadata = Base.metadata
config = context.config


def _url() -> str:
    # Tests pass an explicit URL; otherwise use IB_DATABASE_MIGRATION_URL.
    url = config.attributes.get("url") or get_settings().database_migration_url
    if not url:
        raise RuntimeError("IB_DATABASE_MIGRATION_URL is not set")
    return str(url)


def _include_object(obj: object, name: str | None, type_: str, *_: object) -> bool:
    # Only ib_ tables are ours; anything else in the database is not managed here.
    return not (type_ == "table" and name is not None and not name.startswith("ib_"))


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        version_table=VERSION_TABLE,
        include_object=_include_object,
        compare_type=True,
    )


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        version_table=VERSION_TABLE,
        literal_binds=True,
        include_object=_include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def _run_sync(connection: Connection) -> None:
    _configure(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    engine = create_async_engine(
        _url(), connect_args={"statement_cache_size": 0}, pool_pre_ping=True
    )
    async with engine.connect() as connection:
        await connection.run_sync(_run_sync)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
