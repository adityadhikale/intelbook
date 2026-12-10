"""create-admin: the first Admin can always be (re)started until one can actually sign in.

Each test starts from an empty schema (no Admins at all).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.core.security.crypto import FieldCipher
from app.core.security.tokens import TokenService
from app.db.session import session_factory
from app.models.user import User, UserSession
from app.services.auth import AuthServices, bootstrap_admin
from app.services.email import ConsoleEmailSender
from tests.conftest import make_settings
from tests.db_support import APP_URL, rebuild_schema, requires_db

pytestmark = requires_db
EMAIL = "first.admin@crest.test"


@pytest.fixture
def empty_schema() -> None:
    rebuild_schema()  # runs its own event loop, so it cannot live in the async fixture


@pytest.fixture
async def db(empty_schema: None) -> AsyncIterator[AsyncSession]:
    assert APP_URL
    engine = create_async_engine(APP_URL, pool_size=1, max_overflow=0)
    async with session_factory(engine)() as session:
        yield session
    await engine.dispose()


@pytest.fixture
def svc(tmp_path: Path) -> Iterator[AuthServices]:
    s = make_settings(tmp_path)
    with (tmp_path / "mail.txt").open("w", encoding="utf-8") as mail:
        yield AuthServices(
            TokenService(s.jwt_secret, s.jwt_kid, {}),
            FieldCipher(s.field_encryption_key, s.field_key_version, {}),
            ConsoleEmailSender("noreply@crest.test", stream=mail),
            "https://intelbook.test",
        )


async def _admin(db: AsyncSession, email: str = EMAIL) -> User:
    db.expire_all()
    return (await db.execute(select(User).where(User.email == email))).scalar_one()


async def _actors(db: AsyncSession, event_type: str) -> list[object]:
    rows = await db.execute(
        text("SELECT user_id FROM ib_audit_log WHERE event_type = :e"), {"e": event_type}
    )
    return list(rows.scalars())


async def test_invites_and_reinvites_with_no_actor(db: AsyncSession, svc: AuthServices) -> None:
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "invited"
    first_link = (await _admin(db)).invite_token_hash
    # Invitation expired or lost: running it again sends a new one.
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "invited"
    assert (await _admin(db)).invite_token_hash != first_link
    actors = await _actors(db, "USER_INVITE")
    assert len(actors) == 2 and set(actors) == {None}  # the command, not the invitee


async def test_half_set_up_admin_is_restarted(db: AsyncSession, svc: AuthServices) -> None:
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "invited"
    admin = await _admin(db)
    # Password set, an MFA secret pending, locked out, with a session.
    await db.execute(
        update(User).where(User.id == admin.id).values(
            password_hash="$2b$12$x", invite_token_hash=None, mfa_secret_encrypted=b"\x01" * 40,
            failed_login_count=3, locked_until=text("now() + interval '10 minutes'"),
        )
    )  # fmt: skip
    db.add(UserSession(user_id=admin.id, refresh_token_hash="h" * 64,
                       expires_at=text("now() + interval '1 day'")))  # fmt: skip
    await db.commit()

    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "reset_sent"
    admin = await _admin(db)
    assert admin.mfa_secret_encrypted is None and not admin.mfa_enabled
    assert admin.locked_until is None and admin.failed_login_count == 0
    assert admin.reset_token_hash is not None
    live = await db.execute(
        select(UserSession).where(UserSession.user_id == admin.id, UserSession.revoked_at.is_(None))
    )
    assert list(live.scalars()) == []
    assert "/reset/" in svc.email.sent[-1].text  # type: ignore[attr-defined]
    assert await _actors(db, "PASSWORD_RESET_SENT") == [None]


async def test_refused_cases(db: AsyncSession, svc: AuthServices) -> None:
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "invited"
    await db.execute(update(User).where(User.email == EMAIL).values(is_active=False))
    await db.commit()
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "inactive"

    await db.execute(update(User).where(User.email == EMAIL).values(role="analyst", is_active=True))
    await db.commit()
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "taken"

    # Once an Admin with a password and MFA exists, the command is refused, even for them.
    await db.execute(
        update(User).where(User.email == EMAIL).values(
            role="admin", password_hash="$2b$12$x", mfa_enabled=True
        )
    )  # fmt: skip
    await db.commit()
    before = await _admin(db)
    assert await bootstrap_admin(db, svc, EMAIL, "First Admin") == "exists"
    assert await bootstrap_admin(db, svc, "late@crest.test", "Late") == "exists"
    after = await _admin(db)
    assert after.mfa_enabled and after.reset_token_hash == before.reset_token_hash
