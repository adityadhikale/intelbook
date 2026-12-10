"""One-off database bootstrap, run as the platform admin role (`postgres`).

Creates the two IntelBook roles and gives them exactly what migrations and the app need
(PLAN.md §18.1, ADR 0001 item 7). Idempotent: safe to run again, e.g. to rotate passwords.

- ib_owner: logs in, owns every ib_ table (used only by Alembic).
- ib_app:   logs in, used by the API and worker; table grants come from migrations.

Tables are never created here: Alembic owns the schema. Only standard PostgreSQL is used.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import asyncpg
from sqlalchemy.engine import make_url

OWNER_ROLE = "ib_owner"
APP_ROLE = "ib_app"
EXTENSIONS = ("pgcrypto", "citext", "pg_trgm", "btree_gist")  # PLAN.md §18.11
_SAFE_PASSWORD = re.compile(r"^[A-Za-z0-9]{24,128}$")
_SAFE_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


class BootstrapError(Exception):
    pass


@dataclass(frozen=True)
class ConnectionParams:
    host: str
    port: int
    user: str
    password: str | None
    database: str
    ssl: str | None

    def for_database(self, database: str) -> ConnectionParams:
        return ConnectionParams(self.host, self.port, self.user, self.password, database, self.ssl)


def params_from_url(url: str) -> ConnectionParams:
    parsed = make_url(url)
    ssl = parsed.query.get("ssl")
    return ConnectionParams(
        host=parsed.host or "localhost",
        port=parsed.port or 5432,
        user=parsed.username or "postgres",
        password=parsed.password,
        database=parsed.database or "postgres",
        ssl=ssl if isinstance(ssl, str) else None,
    )


async def connect(params: ConnectionParams) -> asyncpg.Connection:
    return await asyncpg.connect(
        host=params.host,
        port=params.port,
        user=params.user,
        password=params.password,
        database=params.database,
        ssl=params.ssl,
        statement_cache_size=0,
    )


def _check_password(name: str, password: str) -> str:
    # Letters and digits only, so it can be written into ALTER ROLE safely.
    if not _SAFE_PASSWORD.match(password):
        raise BootstrapError(f"{name} must be 24-128 letters and digits")
    return password


def _check_name(name: str) -> str:
    if not _SAFE_NAME.match(name):
        raise BootstrapError(f"Invalid identifier: {name}")
    return name


async def _ensure_role(conn: asyncpg.Connection, role: str, password: str) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_roles WHERE rolname = $1", role)
    attributes = "LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
    verb = "ALTER" if exists else "CREATE"
    await conn.execute(f"{verb} ROLE {role} WITH {attributes} PASSWORD '{password}'")


async def _ensure_database(conn: asyncpg.Connection, database: str) -> None:
    exists = await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", database)
    if not exists:
        await conn.execute(f"CREATE DATABASE {database}")


async def _prepare_database(conn: asyncpg.Connection, database: str) -> str:
    """Grants, extensions and search_path inside one database. Returns the extension schema."""
    has_extensions_schema = await conn.fetchval(
        "SELECT 1 FROM pg_namespace WHERE nspname = 'extensions'"
    )
    ext_schema = "extensions" if has_extensions_schema else "public"
    for ext in EXTENSIONS:
        installed = await conn.fetchval("SELECT 1 FROM pg_extension WHERE extname = $1", ext)
        if not installed:
            await conn.execute(f"CREATE EXTENSION {ext} WITH SCHEMA {ext_schema}")

    statements = [
        f"GRANT CONNECT ON DATABASE {database} TO {OWNER_ROLE}, {APP_ROLE}",
        "REVOKE CREATE ON SCHEMA public FROM PUBLIC",
        f"GRANT USAGE, CREATE ON SCHEMA public TO {OWNER_ROLE}",
        f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}",
    ]
    if ext_schema != "public":
        statements.append(f"GRANT USAGE ON SCHEMA {ext_schema} TO {OWNER_ROLE}, {APP_ROLE}")
    search_path = "public" if ext_schema == "public" else f"public, {ext_schema}"
    for role in (OWNER_ROLE, APP_ROLE):
        statements.append(
            f"ALTER ROLE {role} IN DATABASE {database} SET search_path = {search_path}"
        )
    for sql in statements:
        await conn.execute(sql)
    return ext_schema


async def bootstrap(
    admin_url: str,
    owner_password: str,
    app_password: str,
    databases: list[str],
    create_missing: bool = False,
) -> list[str]:
    """Run the bootstrap. Returns a short, secret-free report."""
    owner_password = _check_password("IB_OWNER_PASSWORD", owner_password)
    app_password = _check_password("IB_APP_PASSWORD", app_password)
    if owner_password == app_password:
        raise BootstrapError("IB_OWNER_PASSWORD and IB_APP_PASSWORD must differ")
    databases = [_check_name(db) for db in databases]

    admin = params_from_url(admin_url)
    report: list[str] = []
    conn = await connect(admin)
    try:
        await _ensure_role(conn, OWNER_ROLE, owner_password)
        await _ensure_role(conn, APP_ROLE, app_password)
        report.append(f"roles {OWNER_ROLE}, {APP_ROLE}: ready (passwords set)")
        if create_missing:
            for db in databases:
                await _ensure_database(conn, db)
    finally:
        await conn.close()

    for db in databases:
        conn = await connect(admin.for_database(db))
        try:
            ext_schema = await _prepare_database(conn, db)
        finally:
            await conn.close()
        report.append(f"database {db}: grants set, extensions in schema {ext_schema}")
    return report
