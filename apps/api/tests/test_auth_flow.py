"""Auth flows end to end through the API, against a real database (ib_test).

Each test gets its own app (fresh rate limits). Users are seeded directly; their passwords
and MFA secrets go through the same hashing and encryption the app uses.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import asyncpg
import pyotp
import pytest
from fastapi.testclient import TestClient

from app.core.security.crypto import FieldCipher
from app.core.security.passwords import hash_password
from app.db.bootstrap import connect, params_from_url
from app.services.email import ConsoleEmailSender
from main import create_app
from tests.conftest import make_settings
from tests.db_support import APP_URL, OWNER_URL, rebuild_schema, requires_db

pytestmark = requires_db

BASE = "/api/v1/intelbook"
PASSWORD = "ledger-otter-quartz-41"
NEW_PASSWORD = "harbour-violet-copper-77"


@pytest.fixture(scope="module", autouse=True)
def fresh_schema() -> Iterator[None]:
    rebuild_schema()
    yield


@pytest.fixture
async def owner() -> AsyncIterator[asyncpg.Connection]:
    assert OWNER_URL
    conn = await connect(params_from_url(OWNER_URL))
    yield conn
    await conn.close()


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = make_settings(tmp_path, database_url=APP_URL, db_pool_size=3, db_max_overflow=0)
    app = create_app(settings)
    app.state.email_sender.stream = (tmp_path / "mail.txt").open("w", encoding="utf-8")
    app.state.auth.email = app.state.email_sender
    with TestClient(app, base_url="https://testserver") as test_client:
        yield test_client
    app.state.email_sender.stream.close()


@dataclass
class Seeded:
    id: uuid.UUID
    email: str
    totp: pyotp.TOTP | None


async def _seed(role: str, *, mfa: bool = False, active: bool = True) -> Seeded:
    assert APP_URL
    email = f"{role}-{uuid.uuid4().hex[:10]}@crest.test"
    secret = pyotp.random_base32() if mfa else None
    conn = await connect(params_from_url(APP_URL))
    try:
        user_id = await conn.fetchval(
            "INSERT INTO ib_users (email, full_name, role, is_active, password_hash, "
            "password_changed_at, mfa_enabled) VALUES ($1, $2, $3, $4, $5, now() - "
            "interval '1 hour', $6) RETURNING id",
            email, f"Test {role.title()}", role, active, await hash_password(PASSWORD), mfa,
        )  # fmt: skip
        if secret:
            settings = make_settings(Path())
            cipher = FieldCipher(settings.field_encryption_key, settings.field_key_version, {})
            await conn.execute(
                "UPDATE ib_users SET mfa_secret_encrypted = $1 WHERE id = $2",
                cipher.encrypt(secret, f"mfa:{user_id}"), user_id,
            )  # fmt: skip
    finally:
        await conn.close()
    return Seeded(user_id, email, pyotp.TOTP(secret) if secret else None)


def seed(role: str, **kwargs: Any) -> Seeded:
    return asyncio.run(_seed(role, **kwargs))


def _code(totp: pyotp.TOTP, offset_steps: int = 0) -> str:
    return totp.at(time.time() + 30 * offset_steps)


def login(client: TestClient, user: Seeded, password: str = PASSWORD, step: int = 0) -> str:
    """Full sign-in; returns the access token (MFA users answer with a TOTP code)."""
    r = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    if data.get("mfaRequired"):
        assert user.totp is not None
        r = client.post(
            f"{BASE}/auth/mfa/verify",
            json={"mfaTicket": data["mfaTicket"], "code": _code(user.totp, step)},
        )
        assert r.status_code == 200, r.text
        data = r.json()["data"]
    return str(data["accessToken"])


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def last_link(client: TestClient, kind: str) -> str:
    sender: ConsoleEmailSender = client.app.state.email_sender  # type: ignore[attr-defined]
    text = sender.sent[-1].text
    match = re.search(rf"/{kind}/([A-Za-z0-9_-]+)", text)
    assert match, text
    return match.group(1)


async def _sql(owner: asyncpg.Connection, sql: str, *args: Any) -> Any:
    return await owner.fetchval(sql, *args)


# --- Basics ------------------------------------------------------------------------------


def test_there_is_no_signup_route(client: TestClient) -> None:
    for path in ("/auth/signup", "/auth/register", "/users", "/signup"):
        assert client.post(f"{BASE}{path}", json={}).status_code in (404, 405)


def test_protected_routes_need_a_valid_token(client: TestClient) -> None:
    assert client.get(f"{BASE}/auth/me").status_code == 401
    assert client.get(f"{BASE}/admin/users").status_code == 401
    r = client.get(f"{BASE}/auth/me", headers=bearer("not.a.token"))
    assert r.status_code == 401
    assert r.json()["errors"][0]["code"] == "TOKEN_INVALID"


def test_viewer_and_analyst_cannot_use_admin_routes(client: TestClient) -> None:
    for role in ("viewer", "analyst"):
        token = login(client, seed(role))
        assert client.get(f"{BASE}/auth/me", headers=bearer(token)).json()["data"]["role"] == role
        r = client.get(f"{BASE}/admin/users", headers=bearer(token))
        assert r.status_code == 403


def test_login_sets_a_strict_http_only_refresh_cookie(client: TestClient) -> None:
    user = seed("analyst")
    r = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD})
    cookies = {c.split("=", 1)[0]: c.lower() for c in r.headers.get_list("set-cookie")}
    for part in ("HttpOnly", "Secure", "SameSite=strict", f"Path={BASE}/auth"):
        assert part.lower() in cookies["ib_refresh"]
    assert "refresh" not in r.text.lower().replace("ib_refresh", "")
    # The page hint: no secret, sent on every page path, Lax so email links still see it.
    for part in ("ib_session=1", "HttpOnly", "Secure", "SameSite=lax", "Path=/;"):
        assert part.lower() in cookies["ib_session"] + ";"


def test_wrong_password_and_unknown_email_look_the_same(client: TestClient) -> None:
    user = seed("analyst")
    wrong = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": "nope-x"})
    unknown = client.post(
        f"{BASE}/auth/token", json={"email": "nobody@crest.test", "password": "nope-x"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["message"] == unknown.json()["message"] == "Email or password is incorrect."


# --- Lockout -----------------------------------------------------------------------------


async def test_five_failures_lock_the_account(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    statuses = [
        client.post(
            f"{BASE}/auth/token", json={"email": user.email, "password": "wrong-pw"}
        ).status_code
        for _ in range(5)
    ]
    assert statuses == [401, 401, 401, 401, 423]
    r = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 423
    assert r.json()["message"] == "Account locked for 15 minutes."
    locked = await _sql(
        owner, "SELECT count(*) FROM ib_audit_log WHERE event_type = 'LOGIN_LOCKED' "
        "AND entity_id = $1", user.id,
    )  # fmt: skip
    assert locked == 1
    # After the lock expires the right password works again.
    await owner.execute(
        "UPDATE ib_users SET locked_until = now() - interval '1 minute' WHERE id = $1", user.id
    )
    assert login(client, user)


async def test_mfa_guesses_count_and_a_correct_password_does_not_reset_them(
    client: TestClient,
) -> None:
    user = await _seed("analyst", mfa=True)
    for attempt in range(5):
        r = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD})
        if r.status_code == 423:
            break
        ticket = r.json()["data"]["mfaTicket"]
        r = client.post(f"{BASE}/auth/mfa/verify", json={"mfaTicket": ticket, "code": "000000"})
        assert r.status_code == (423 if attempt == 4 else 401), (attempt, r.text)
    r = client.post(f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD})
    assert r.status_code == 423


# --- MFA ---------------------------------------------------------------------------------


def test_a_totp_code_works_only_once(client: TestClient) -> None:
    user = seed("analyst", mfa=True)
    assert user.totp
    code = _code(user.totp)
    for expected in (200, 401):
        ticket = client.post(
            f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD}
        ).json()["data"]["mfaTicket"]
        r = client.post(f"{BASE}/auth/mfa/verify", json={"mfaTicket": ticket, "code": code})
        assert r.status_code == expected


def test_mfa_ticket_is_not_an_access_token(client: TestClient) -> None:
    user = seed("analyst", mfa=True)
    ticket = client.post(
        f"{BASE}/auth/token", json={"email": user.email, "password": PASSWORD}
    ).json()["data"]["mfaTicket"]
    assert client.get(f"{BASE}/auth/me", headers=bearer(ticket)).status_code == 401


# --- Invitations and MFA enrolment -------------------------------------------------------


def test_admin_invites_an_analyst_who_sets_a_password(client: TestClient) -> None:
    admin = seed("admin", mfa=True)
    token = login(client, admin)
    email = f"new-{uuid.uuid4().hex[:8]}@crest.test"
    r = client.post(
        f"{BASE}/admin/users",
        json={"email": email, "fullName": "New Analyst", "role": "analyst"},
        headers=bearer(token),
    )
    assert r.status_code == 201, r.text
    assert r.json()["data"]["invitePending"] is True
    invite = last_link(client, "invite")

    weak = client.post(
        f"{BASE}/auth/invite/accept", json={"token": invite, "password": "password1234"}
    )
    assert weak.status_code == 422
    assert weak.json()["errors"][0]["code"] == "PASSWORD_POLICY"

    r = client.post(f"{BASE}/auth/invite/accept", json={"token": invite, "password": PASSWORD})
    assert r.status_code == 200, r.text
    access = r.json()["data"]["accessToken"]
    assert client.get(f"{BASE}/auth/me", headers=bearer(access)).json()["data"]["email"] == email
    again = client.post(f"{BASE}/auth/invite/accept", json={"token": invite, "password": PASSWORD})
    assert again.status_code == 400  # single use
    dup = client.post(
        f"{BASE}/admin/users",
        json={"email": email.upper(), "fullName": "Dup", "role": "viewer"},
        headers=bearer(token),
    )
    assert dup.status_code == 409


async def test_expired_invitation_is_refused(client: TestClient, owner: asyncpg.Connection) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    email = f"late-{uuid.uuid4().hex[:8]}@crest.test"
    client.post(f"{BASE}/admin/users", json={"email": email, "fullName": "Late", "role": "viewer"},
                headers=bearer(token))  # fmt: skip
    invite = last_link(client, "invite")
    await owner.execute(
        "UPDATE ib_users SET invite_expires_at = now() - interval '1 minute' WHERE email = $1",
        email,
    )
    r = client.post(f"{BASE}/auth/invite/accept", json={"token": invite, "password": PASSWORD})
    assert r.status_code == 400
    assert r.json()["message"] == "This invitation has expired. Ask an Admin to resend it."


def test_invited_admin_must_enrol_mfa_before_getting_a_session(client: TestClient) -> None:
    admin = seed("admin", mfa=True)
    token = login(client, admin)
    email = f"boss-{uuid.uuid4().hex[:8]}@crest.test"
    client.post(f"{BASE}/admin/users", json={"email": email, "fullName": "Second Admin",
                "role": "admin"}, headers=bearer(token))  # fmt: skip
    r = client.post(
        f"{BASE}/auth/invite/accept",
        json={"token": last_link(client, "invite"), "password": PASSWORD},
    )
    data = r.json()["data"]
    assert data["mfaEnrollmentRequired"] is True and "accessToken" not in data
    ticket = data["enrollmentTicket"]
    assert client.get(f"{BASE}/auth/me", headers=bearer(ticket)).status_code == 401

    enrol = client.post(f"{BASE}/auth/mfa/enroll", json={"enrollmentTicket": ticket}).json()["data"]
    assert enrol["otpauthUri"].startswith("otpauth://totp/IntelBook:")
    totp = pyotp.TOTP(enrol["secret"])
    bad = client.post(
        f"{BASE}/auth/mfa/confirm", json={"enrollmentTicket": ticket, "code": "000000"}
    )
    assert bad.status_code == 401
    r = client.post(
        f"{BASE}/auth/mfa/confirm", json={"enrollmentTicket": ticket, "code": totp.now()}
    )
    assert r.status_code == 200, r.text
    data = r.json()["data"]
    assert len(data["recoveryCodes"]) == 10
    me = client.get(f"{BASE}/auth/me", headers=bearer(data["accessToken"])).json()["data"]
    assert me["role"] == "admin" and me["mfaEnabled"] is True

    # A recovery code signs in once.
    second = Seeded(uuid.UUID(me["id"]), email, totp)
    for expected in (200, 401):
        ticket = client.post(
            f"{BASE}/auth/token", json={"email": second.email, "password": PASSWORD}
        ).json()["data"]["mfaTicket"]
        r = client.post(
            f"{BASE}/auth/mfa/verify", json={"mfaTicket": ticket, "code": data["recoveryCodes"][0]}
        )
        assert r.status_code == expected


def test_password_alone_never_lets_an_admin_set_up_mfa(client: TestClient) -> None:
    admin = seed("admin")  # e.g. after an MFA reset or a promotion
    r = client.post(f"{BASE}/auth/token", json={"email": admin.email, "password": PASSWORD})
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_SETUP_LINK_REQUIRED"
    assert "enrollmentTicket" not in r.text


def _enrol_with_ticket(client: TestClient, ticket: str) -> dict[str, Any]:
    secret = client.post(f"{BASE}/auth/mfa/enroll", json={"enrollmentTicket": ticket}).json()[
        "data"
    ]["secret"]
    r = client.post(
        f"{BASE}/auth/mfa/confirm",
        json={"enrollmentTicket": ticket, "code": pyotp.TOTP(secret).now()},
    )
    assert r.status_code == 200, r.text
    return dict(r.json()["data"])


async def test_enrolment_is_refused_while_locked(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    email = f"lock-{uuid.uuid4().hex[:8]}@crest.test"
    client.post(f"{BASE}/admin/users", json={"email": email, "fullName": "Locked Admin",
                "role": "admin"}, headers=bearer(token))  # fmt: skip
    r = client.post(
        f"{BASE}/auth/invite/accept",
        json={"token": last_link(client, "invite"), "password": PASSWORD},
    )
    ticket = r.json()["data"]["enrollmentTicket"]
    await owner.execute(
        "UPDATE ib_users SET locked_until = now() + interval '15 minutes' WHERE email = $1", email
    )
    r = client.post(f"{BASE}/auth/mfa/enroll", json={"enrollmentTicket": ticket})
    assert r.status_code == 423
    r = client.post(f"{BASE}/auth/mfa/confirm", json={"enrollmentTicket": ticket, "code": "123456"})
    assert r.status_code == 423


# --- Refresh, idle and absolute limits, logout -------------------------------------------


def test_refresh_rotates_and_reuse_ends_the_session(client: TestClient) -> None:
    user = seed("analyst")
    login(client, user)
    first = client.cookies.get("ib_refresh")
    r = client.post(f"{BASE}/auth/refresh")
    assert r.status_code == 200, r.text
    second = client.cookies.get("ib_refresh")
    assert second and second != first

    # The old token comes back (a stolen copy): the whole session ends.
    assert first
    client.cookies.clear()
    client.cookies.set("ib_refresh", first)
    assert client.post(f"{BASE}/auth/refresh").status_code == 401
    client.cookies.clear()
    client.cookies.set("ib_refresh", second)
    assert client.post(f"{BASE}/auth/refresh").status_code == 401


async def test_idle_session_cannot_refresh(client: TestClient, owner: asyncpg.Connection) -> None:
    user = await _seed("analyst")
    login(client, user)
    await owner.execute(
        "UPDATE ib_sessions SET last_seen_at = now() - interval '121 minutes' WHERE user_id = $1",
        user.id,
    )
    r = client.post(f"{BASE}/auth/refresh")
    assert r.status_code == 401
    assert r.json()["errors"][0]["code"] == "SESSION_EXPIRED"
    assert 'ib_refresh=""' in r.headers.get("set-cookie", "") or "Max-Age=0" in r.headers.get(
        "set-cookie", ""
    )
    expired = await _sql(
        owner, "SELECT count(*) FROM ib_audit_log WHERE event_type = 'SESSION_EXPIRED' "
        "AND entity_id = $1", user.id,
    )  # fmt: skip
    assert expired == 1


async def test_refreshing_alone_does_not_keep_a_session_alive(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    login(client, user)
    await owner.execute(
        "UPDATE ib_sessions SET last_seen_at = now() - interval '100 minutes' WHERE user_id = $1",
        user.id,
    )
    assert client.post(f"{BASE}/auth/refresh").status_code == 200  # timer refresh, no activity
    await owner.execute(
        "UPDATE ib_sessions SET last_seen_at = last_seen_at - interval '21 minutes' "
        "WHERE user_id = $1", user.id,
    )  # fmt: skip
    r = client.post(f"{BASE}/auth/refresh")
    assert r.status_code == 401
    assert r.json()["errors"][0]["code"] == "SESSION_EXPIRED"


async def test_absolute_limit_ends_even_an_active_session(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    access = login(client, user)
    await owner.execute(
        "UPDATE ib_sessions SET created_at = now() - interval '12 hours 1 minute' "
        "WHERE user_id = $1", user.id,
    )  # fmt: skip
    assert client.get(f"{BASE}/auth/me", headers=bearer(access)).status_code == 401
    assert client.post(f"{BASE}/auth/refresh").status_code == 401


def test_logout_ends_the_session(client: TestClient) -> None:
    access = login(client, seed("viewer"))
    old_refresh = client.cookies.get("ib_refresh")
    r = client.post(f"{BASE}/auth/logout", headers=bearer(access))
    assert r.status_code == 200
    cleared = {c.split("=", 1)[0]: c for c in r.headers.get_list("set-cookie")}
    assert "Max-Age=0" in cleared["ib_refresh"] and "Max-Age=0" in cleared["ib_session"]
    assert client.get(f"{BASE}/auth/me", headers=bearer(access)).status_code == 401
    assert old_refresh
    client.cookies.set("ib_refresh", old_refresh)  # even if the browser kept it
    assert client.post(f"{BASE}/auth/refresh").status_code == 401


def test_me_lists_permissions_for_the_role(client: TestClient) -> None:
    me = client.get(f"{BASE}/auth/me", headers=bearer(login(client, seed("viewer")))).json()
    assert "generate_reports" in me["data"]["permissions"]
    assert "upload_template" not in me["data"]["permissions"]


# --- Administration ----------------------------------------------------------------------


def test_deactivation_takes_effect_immediately(client: TestClient) -> None:
    admin, analyst = seed("admin", mfa=True), seed("analyst")
    analyst_token = login(client, analyst)
    admin_token = login(client, admin)
    r = client.put(f"{BASE}/admin/users/{analyst.id}", json={"isActive": False},
                   headers=bearer(admin_token))  # fmt: skip
    assert r.status_code == 200, r.text
    assert client.get(f"{BASE}/auth/me", headers=bearer(analyst_token)).status_code == 401
    r = client.post(f"{BASE}/auth/token", json={"email": analyst.email, "password": PASSWORD})
    assert r.status_code == 401


async def test_role_change_needs_recent_mfa_and_takes_effect(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin, viewer = await _seed("admin", mfa=True), await _seed("viewer")
    viewer_token = login(client, viewer)
    admin_token = login(client, admin)
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() - interval '13 hours' WHERE user_id = $1",
        admin.id,
    )
    r = client.put(f"{BASE}/admin/users/{viewer.id}", json={"role": "analyst"},
                   headers=bearer(admin_token))  # fmt: skip
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_REQUIRED"
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() WHERE user_id = $1", admin.id
    )
    r = client.put(f"{BASE}/admin/users/{viewer.id}", json={"role": "analyst"},
                   headers=bearer(admin_token))  # fmt: skip
    assert r.status_code == 200, r.text
    # Sessions from before the change end; the next sign-in carries the new role.
    assert client.get(f"{BASE}/auth/me", headers=bearer(viewer_token)).status_code == 401
    me = client.get(f"{BASE}/auth/me", headers=bearer(login(client, viewer))).json()["data"]
    assert me["role"] == "analyst"


async def test_admin_routes_need_an_mfa_verified_session(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = NULL WHERE user_id = $1", admin.id
    )
    r = client.get(f"{BASE}/admin/users", headers=bearer(token))
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_REQUIRED"


def test_promotion_to_admin_needs_mfa_set_up_from_an_emailed_link(client: TestClient) -> None:
    admin, analyst = seed("admin", mfa=True), seed("analyst")
    analyst_token = login(client, analyst)
    admin_token = login(client, admin)
    r = client.put(f"{BASE}/admin/users/{analyst.id}", json={"role": "admin"},
                   headers=bearer(admin_token))  # fmt: skip
    assert r.status_code == 200, r.text
    # The old (non-MFA) session is gone, and the password alone gives no Admin access.
    assert client.get(f"{BASE}/admin/users", headers=bearer(analyst_token)).status_code == 401
    r = client.post(f"{BASE}/auth/token", json={"email": analyst.email, "password": PASSWORD})
    assert r.status_code == 403
    # The emailed link leads to a password and then MFA, then a full Admin session.
    r = client.post(
        f"{BASE}/auth/password/reset",
        json={"token": last_link(client, "reset"), "password": NEW_PASSWORD},
    )
    assert r.status_code == 200, r.text
    data = _enrol_with_ticket(client, r.json()["data"]["enrollmentTicket"])
    assert client.get(f"{BASE}/admin/users", headers=bearer(data["accessToken"])).status_code == 200


async def test_inviting_an_admin_needs_recent_mfa(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    await owner.execute(
        "UPDATE ib_sessions SET mfa_verified_at = now() - interval '13 hours' WHERE user_id = $1",
        admin.id,
    )
    r = client.post(
        f"{BASE}/admin/users",
        json={"email": f"x-{uuid.uuid4().hex[:8]}@crest.test", "fullName": "X", "role": "admin"},
        headers=bearer(token),
    )
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_REQUIRED"


def test_promotion_discards_mfa_set_up_before_it(client: TestClient) -> None:
    # The analyst's own factor may have been enrolled from a password-only session.
    admin, analyst = seed("admin", mfa=True), seed("analyst", mfa=True)
    admin_token = login(client, admin)
    r = client.put(f"{BASE}/admin/users/{analyst.id}", json={"role": "admin"},
                   headers=bearer(admin_token))  # fmt: skip
    assert r.json()["data"]["mfaEnabled"] is False
    r = client.post(f"{BASE}/auth/token", json={"email": analyst.email, "password": PASSWORD})
    assert r.status_code == 403
    r = client.post(
        f"{BASE}/auth/password/reset",
        json={"token": last_link(client, "reset"), "password": NEW_PASSWORD},
    )
    assert r.json()["data"]["mfaEnrollmentRequired"] is True


async def test_password_change_is_refused_while_locked(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    token = login(client, user)
    await owner.execute(
        "UPDATE ib_users SET locked_until = now() + interval '15 minutes' WHERE id = $1", user.id
    )
    r = client.post(
        f"{BASE}/auth/password/change",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers=bearer(token),
    )
    assert r.status_code == 423


async def test_admin_link_rule_has_no_side_doors(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    # A signed-in Admin cannot set up MFA with a bearer token.
    admin = await _seed("admin", mfa=True)
    token = login(client, admin)
    r = client.post(f"{BASE}/auth/mfa/enroll", json={}, headers=bearer(token))
    assert r.status_code == 403
    assert r.json()["errors"][0]["code"] == "MFA_SETUP_LINK_REQUIRED"

    # A password-only attempt on an Admin without MFA is audited.
    bare = await _seed("admin")
    r = client.post(f"{BASE}/auth/token", json={"email": bare.email, "password": PASSWORD})
    assert r.status_code == 403
    reason = await _sql(
        owner, "SELECT reason FROM ib_audit_log WHERE event_type = 'LOGIN_FAIL' "
        "AND entity_id = $1", bare.id,
    )  # fmt: skip
    assert reason == "mfa setup link required"


async def test_old_enrolment_ticket_dies_when_mfa_is_reset_again(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    admin, other = await _seed("admin", mfa=True), await _seed("admin", mfa=True)
    token = login(client, admin)
    reset = f"{BASE}/admin/users/{other.id}/mfa-reset"
    assert client.post(reset, headers=bearer(token)).status_code == 200
    r = client.post(
        f"{BASE}/auth/password/reset",
        json={"token": last_link(client, "reset"), "password": NEW_PASSWORD},
    )
    assert r.status_code == 200, r.text
    old_ticket = r.json()["data"]["enrollmentTicket"]
    # Before it is used, the MFA is reset again (new link sent): the old ticket stops.
    await owner.execute("UPDATE ib_users SET mfa_enabled = true WHERE id = $1", other.id)
    assert client.post(reset, headers=bearer(token)).status_code == 200
    r = client.post(f"{BASE}/auth/mfa/enroll", json={"enrollmentTicket": old_ticket})
    assert r.status_code == 401
    assert r.json()["errors"][0]["code"] == "TICKET_INVALID"
    # Still refused after the new link is used.
    r = client.post(
        f"{BASE}/auth/password/reset",
        json={"token": last_link(client, "reset"), "password": PASSWORD},
    )
    assert r.status_code == 200, r.text
    r = client.post(f"{BASE}/auth/mfa/enroll", json={"enrollmentTicket": old_ticket})
    assert r.status_code == 401


async def test_password_change_clears_earlier_failures(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    await owner.execute("UPDATE ib_users SET failed_login_count = 4 WHERE id = $1", user.id)
    token = login(client, user)  # a session issue already clears it; set it again
    await owner.execute("UPDATE ib_users SET failed_login_count = 4 WHERE id = $1", user.id)
    r = client.post(
        f"{BASE}/auth/password/change",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers=bearer(token),
    )
    assert r.status_code == 200, r.text
    assert await _sql(owner, "SELECT failed_login_count FROM ib_users WHERE id = $1", user.id) == 0


def test_signed_in_users_without_admin_role_can_enrol_mfa(client: TestClient) -> None:
    token = login(client, seed("viewer"))
    r = client.post(f"{BASE}/auth/mfa/enroll", json={}, headers=bearer(token))
    assert r.status_code == 200, r.text
    secret = r.json()["data"]["secret"]
    r = client.post(
        f"{BASE}/auth/mfa/confirm", json={"code": pyotp.TOTP(secret).now()}, headers=bearer(token)
    )
    assert r.status_code == 200, r.text
    assert "accessToken" not in r.json()["data"]  # the current session continues


def test_admin_cannot_demote_or_deactivate_themselves(client: TestClient) -> None:
    admin = seed("admin", mfa=True)
    token = login(client, admin)
    for body in ({"role": "viewer"}, {"isActive": False}):
        r = client.put(f"{BASE}/admin/users/{admin.id}", json=body, headers=bearer(token))
        assert r.status_code == 409


def test_reset_link_sets_a_new_password_and_ends_old_sessions(client: TestClient) -> None:
    admin, analyst = seed("admin", mfa=True), seed("analyst")
    old_token = login(client, analyst)
    admin_token = login(client, admin)
    r = client.post(f"{BASE}/admin/users/{analyst.id}/reset-link", headers=bearer(admin_token))
    assert r.status_code == 200
    reset = last_link(client, "reset")
    r = client.post(f"{BASE}/auth/password/reset", json={"token": reset, "password": NEW_PASSWORD})
    assert r.status_code == 200, r.text
    assert client.get(f"{BASE}/auth/me", headers=bearer(old_token)).status_code == 401
    assert login(client, analyst, NEW_PASSWORD)
    again = client.post(f"{BASE}/auth/password/reset", json={"token": reset, "password": PASSWORD})
    assert again.status_code == 400


def test_mfa_reset_sends_an_admin_back_to_enrolment(client: TestClient) -> None:
    admin, other = seed("admin", mfa=True), seed("admin", mfa=True)
    token = login(client, admin)
    r = client.post(f"{BASE}/admin/users/{other.id}/mfa-reset", headers=bearer(token))
    assert r.status_code == 200
    # Password alone is refused; the reset link emailed with the MFA reset leads to enrolment.
    r = client.post(f"{BASE}/auth/token", json={"email": other.email, "password": PASSWORD})
    assert r.status_code == 403
    r = client.post(
        f"{BASE}/auth/password/reset",
        json={"token": last_link(client, "reset"), "password": NEW_PASSWORD},
    )
    assert r.json()["data"]["mfaEnrollmentRequired"] is True
    data = _enrol_with_ticket(client, r.json()["data"]["enrollmentTicket"])
    assert len(data["recoveryCodes"]) == 10


def test_password_change_keeps_this_session_only(client: TestClient) -> None:
    user = seed("analyst")
    other_session = login(client, user)
    current = login(client, user)
    r = client.post(
        f"{BASE}/auth/password/change",
        json={"currentPassword": PASSWORD, "newPassword": NEW_PASSWORD},
        headers=bearer(current),
    )
    assert r.status_code == 200, r.text
    assert client.get(f"{BASE}/auth/me", headers=bearer(current)).status_code == 200
    assert client.get(f"{BASE}/auth/me", headers=bearer(other_session)).status_code == 401


async def test_password_change_guessing_locks_and_ends_sessions(
    client: TestClient, owner: asyncpg.Connection
) -> None:
    user = await _seed("analyst")
    token = login(client, user)
    body = {"currentPassword": "wrong-guess-1", "newPassword": NEW_PASSWORD}
    codes = [
        client.post(f"{BASE}/auth/password/change", json=body, headers=bearer(token)).status_code
        for _ in range(5)
    ]
    assert codes == [400, 400, 400, 400, 423]
    # The session that was guessing is gone, so no further guesses are possible.
    r = client.post(f"{BASE}/auth/password/change", json=body, headers=bearer(token))
    assert r.status_code == 401
    live = await _sql(
        owner, "SELECT count(*) FROM ib_sessions WHERE user_id = $1 AND revoked_at IS NULL",
        user.id,
    )  # fmt: skip
    assert live == 0


def test_login_is_rate_limited_per_email(client: TestClient) -> None:
    # Unknown email (no lockout), and the IP bucket is emptied each time, so a 429 can only
    # come from the per-email key.
    limiter = client.app.state.rate_limits["login"]  # type: ignore[attr-defined]
    email = f"nobody-{uuid.uuid4().hex[:8]}@crest.test"
    codes = []
    for _ in range(11):
        limiter._hits.pop("ip:testclient", None)
        codes.append(
            client.post(f"{BASE}/auth/token", json={"email": email, "password": "x"}).status_code
        )
    assert codes[:10] == [401] * 10 and codes[10] == 429


def test_unknown_body_fields_are_refused(client: TestClient) -> None:
    r = client.post(
        f"{BASE}/auth/token", json={"email": "a@crest.test", "password": "x", "role": "admin"}
    )
    assert r.status_code == 422


async def test_audit_chain_is_intact_after_all_auth_activity(owner: asyncpg.Connection) -> None:
    from sqlalchemy.ext.asyncio import create_async_engine

    from app.db.session import session_factory
    from app.services.audit import verify_chain

    assert APP_URL
    engine = create_async_engine(APP_URL, pool_size=1, max_overflow=0)
    try:
        async with session_factory(engine)() as session:
            report = await verify_chain(session)
    finally:
        await engine.dispose()
    assert report.ok, report.summary()
    assert report.rows_checked > 20
