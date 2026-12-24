"""The API for the browser end-to-end tests (apps/web/e2e), on the test database.

Rebuilds the ib_ schema on IB_TEST_DATABASE_*, seeds synthetic users, writes their generated
credentials to <state>/seed.json for Playwright, saves every email to <state>/outbox/ and then
serves. Test-only: it refuses any database whose name does not end in "_test".

    uv run python -m tests.e2e_server --port 8100 --web-origin http://127.0.0.1:3100 \\
        --state ../web/e2e/.state
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pyotp
import uvicorn
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.core.ratelimit import RateLimiter
from app.core.security.crypto import FieldCipher
from app.core.security.passwords import hash_password
from app.db.bootstrap import connect, params_from_url
from app.db.session import session_factory
from app.services.email import ConsoleEmailSender, EmailMessage
from app.worker.handlers import build_handlers
from app.worker.runner import run_forever
from main import create_app
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema

# Synthetic people only: no client data in dev or test.
USERS = {
    "admin": ("admin", "Asha Admin", True),
    "viewer": ("viewer", "Vikram Viewer", False),
    "analyst": ("analyst", "Anil Analyst", False),
}


class OutboxEmailSender(ConsoleEmailSender):
    """Prints like the console sender and also saves each email as JSON for the tests."""

    def __init__(self, sender: str, outbox: Path) -> None:
        super().__init__(sender)
        self.outbox = outbox

    async def send(self, message: EmailMessage) -> None:
        await super().send(message)
        name = f"{time.time_ns()}-{secrets.token_hex(4)}.json"
        (self.outbox / name).write_text(json.dumps(asdict(message)), encoding="utf-8")


def _check_test_database() -> None:
    if not (APP_URL and OWNER_URL):
        sys.exit("IB_TEST_DATABASE_URL and IB_TEST_DATABASE_MIGRATION_URL must be set")
    for url in (APP_URL, OWNER_URL):
        if not params_from_url(url).database.endswith("_test"):
            sys.exit("e2e_server only runs on a database whose name ends in _test")


async def _seed(settings: Settings, run: str) -> dict[str, Any]:
    assert APP_URL
    cipher = FieldCipher(settings.field_encryption_key, settings.field_key_version, {})
    seeded: dict[str, Any] = {}
    conn = await connect(params_from_url(APP_URL))
    try:
        for key, (role, name, mfa) in USERS.items():
            email = f"{key}-{run}@crest.test"
            password = f"e2e-{secrets.token_urlsafe(18)}"
            secret = pyotp.random_base32() if mfa else None
            user_id = await conn.fetchval(
                "INSERT INTO ib_users (email, full_name, role, is_active, password_hash, "
                "password_changed_at, mfa_enabled) VALUES ($1, $2, $3, true, $4, now(), $5) "
                "RETURNING id",
                email, name, role, await hash_password(password), mfa,
            )  # fmt: skip
            if secret:
                await conn.execute(
                    "UPDATE ib_users SET mfa_secret_encrypted = $1 WHERE id = $2",
                    cipher.encrypt(secret, f"mfa:{user_id}"), user_id,
                )  # fmt: skip
            seeded[key] = {
                "email": email,
                "password": password,
                "fullName": name,
                "totpSecret": secret,
            }
    finally:
        await conn.close()
    return seeded


def _start_worker(settings: Settings) -> None:
    """The job worker, in this process, so a browser test sees an upload read. A daemon thread
    with its own event loop and connections; it ends with the server."""
    assert APP_URL

    async def work() -> None:
        engine = create_async_engine(APP_URL, pool_size=3, max_overflow=1)
        try:
            await run_forever(
                session_factory(engine), build_handlers(settings), stop=asyncio.Event(),
                poll_seconds=0.5,
            )  # fmt: skip
        finally:
            await engine.dispose()

    threading.Thread(target=lambda: asyncio.run(work()), daemon=True, name="e2e-worker").start()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--port", type=int, default=8100)
    parser.add_argument("--web-origin", default="http://127.0.0.1:3100")
    parser.add_argument("--state", type=Path, required=True)
    args = parser.parse_args(argv)

    _check_test_database()
    state: Path = args.state.resolve()
    if state.name != ".state":
        sys.exit("--state must be the e2e .state folder; it is emptied on every start")
    shutil.rmtree(state, ignore_errors=True)
    (state / "outbox").mkdir(parents=True, exist_ok=True)

    settings = Settings(
        environment="dev",
        database_url=APP_URL,
        web_origin=args.web_origin,
        allowed_hosts=["127.0.0.1", "localhost"],
        local_file_root=state / "files",
        db_pool_size=3,
        db_max_overflow=0,
    )
    rebuild_schema()
    run = secrets.token_hex(3)
    seeded = asyncio.run(_seed(settings, run))
    if os.environ.get("IB_E2E_PERF"):  # for e2e/perf.spec.ts: a book of the Phase 1 size
        from tests import perf

        asyncio.run(perf.fill_test_database())
    (state / "seed.json").write_text(json.dumps({"run": run, "users": seeded}), encoding="utf-8")

    app = create_app(settings)
    sender = OutboxEmailSender(settings.email_from, state / "outbox")
    app.state.email_sender = sender
    app.state.auth.email = sender
    # One browser signs in many times a minute; the limits themselves are tested in pytest.
    app.state.rate_limits = {
        "login": RateLimiter(limit=1000, window_seconds=60),
        "token": RateLimiter(limit=1000, window_seconds=60),
        "pan": RateLimiter(limit=1000, window_seconds=600),
        "report": RateLimiter(limit=1000, window_seconds=3600),
        "upload": RateLimiter(limit=1000, window_seconds=60),
        "user": RateLimiter(limit=100_000, window_seconds=60),
    }
    _start_worker(settings)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
