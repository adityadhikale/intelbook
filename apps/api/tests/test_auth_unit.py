"""Auth building blocks without a database: passwords, encryption, tokens, TOTP, limits."""

from __future__ import annotations

import base64
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import jwt
import pyotp
import pytest
from pydantic import ValidationError

from app.core.config import DEV_FIELD_KEY
from app.core.errors import AppError
from app.core.ratelimit import RateLimiter
from app.core.security.crypto import CryptoError, FieldCipher
from app.core.security.passwords import (
    PasswordPolicyError,
    check_password_policy,
    hash_password,
    verify_password,
)
from app.core.security.tokens import TokenError, TokenService, hash_opaque_token, new_opaque_token
from app.core.security.totp import (
    hash_recovery_code,
    matching_step,
    new_recovery_codes,
    provisioning_uri,
)
from tests.conftest import make_settings

# --- Passwords ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("password", "reason"),
    [
        ("short-pass1", "at least 12"),
        ("x" * 129, "at most 128"),
        ("aaaaaaaaaaaaaa", "repeat"),
        ("password1234", "too common"),
        ("PASSWORD1234", "too common"),
        ("Password1234!", "too common"),
        ("!!qwerty123456", "too common"),
        ("1234567890123", "too common"),
        ("priya.sharma-2026-x", "email name"),
    ],
)
def test_password_policy_refuses(password: str, reason: str) -> None:
    with pytest.raises(PasswordPolicyError, match=reason):
        check_password_policy(password, "priya.sharma@crest.test")


@pytest.mark.parametrize(
    "password", ["correct horse battery staple", "Tz7#mVq2!pLw9x", "ledger-otter-quartz-41"]
)
def test_password_policy_accepts_strong_passwords(password: str) -> None:
    check_password_policy(password, "priya.sharma@crest.test")


def test_common_list_is_loaded_and_hashed() -> None:
    from app.core.security.passwords import COMMON_LIST, _common_hashes

    assert len(_common_hashes()) > 2000
    text = Path(COMMON_LIST).read_text(encoding="utf-8")
    assert "password" not in text.split("#")[-1]  # entries are hashes, not words


async def test_password_hash_round_trip_and_long_passwords() -> None:
    long_a = "a" * 80 + "-tail-one"
    long_b = "a" * 80 + "-tail-two"  # same first 72 bytes: must still differ
    stored = await hash_password(long_a)
    assert stored.startswith("$2b$12$")
    assert await verify_password(long_a, stored)
    assert not await verify_password(long_b, stored)
    assert not await verify_password("anything", None)
    assert not await verify_password("anything", "not-a-hash")


# --- Field encryption --------------------------------------------------------------------


def _key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def test_cipher_round_trip_and_format() -> None:
    cipher = FieldCipher(_key(), 3, {})
    blob = cipher.encrypt("JBSWY3DPEHPK3PXP", "mfa:u1")
    assert blob[0] == 3 and len(blob) == 1 + 12 + 16 + 16
    assert cipher.decrypt(blob, "mfa:u1") == "JBSWY3DPEHPK3PXP"
    assert cipher.encrypt("same", "p") != cipher.encrypt("same", "p")  # fresh nonce


def test_cipher_binds_purpose_and_detects_tampering() -> None:
    cipher = FieldCipher(_key(), 1, {})
    blob = cipher.encrypt("secret", "mfa:user-a")
    with pytest.raises(CryptoError):
        cipher.decrypt(blob, "mfa:user-b")
    tampered = blob[:-1] + bytes([blob[-1] ^ 1])
    with pytest.raises(CryptoError):
        cipher.decrypt(tampered, "mfa:user-a")


def test_cipher_rotation_reads_old_values() -> None:
    old, new = _key(), _key()
    blob = FieldCipher(old, 1, {}).encrypt("value", "p")
    rotated = FieldCipher(new, 2, {1: old})
    assert rotated.decrypt(blob, "p") == "value"
    assert rotated.encrypt("value", "p")[0] == 2
    with pytest.raises(CryptoError, match="unknown key version"):
        FieldCipher(new, 2, {}).decrypt(blob, "p")


def test_cipher_rejects_bad_keys() -> None:
    with pytest.raises(CryptoError):
        FieldCipher("not base64!", 1, {})
    with pytest.raises(CryptoError, match="32 bytes"):
        FieldCipher(base64.b64encode(b"short").decode(), 1, {})
    assert len(base64.b64decode(DEV_FIELD_KEY)) == 32


# --- Tokens ------------------------------------------------------------------------------


def _tokens() -> TokenService:
    return TokenService("s" * 40, "k2", {"k1": "o" * 40})


def test_access_token_round_trip() -> None:
    svc = _tokens()
    user, session = uuid.uuid4(), uuid.uuid4()
    token, expires = svc.issue("access", user, session_id=session, role="analyst")
    claims = svc.verify(token, "access")
    assert (claims.user_id, claims.session_id, claims.role) == (user, session, "analyst")
    assert jwt.get_unverified_header(token)["kid"] == "k2"
    assert expires - claims.issued_at == timedelta(minutes=15)


def test_token_kinds_cannot_stand_in_for_each_other() -> None:
    svc = _tokens()
    ticket, _ = svc.issue("mfa_ticket", uuid.uuid4())
    with pytest.raises(TokenError):
        svc.verify(ticket, "access")
    with pytest.raises(TokenError):
        svc.verify(ticket, "enroll_ticket")


def test_ticket_binding_round_trips_and_is_optional() -> None:
    svc = _tokens()
    ticket, _ = svc.issue("enroll_ticket", uuid.uuid4(), binding="abc123")
    assert svc.verify(ticket, "enroll_ticket").binding == "abc123"
    plain, _ = svc.issue("mfa_ticket", uuid.uuid4())
    assert svc.verify(plain, "mfa_ticket").binding is None


def test_tokens_signed_with_old_keys_still_verify() -> None:
    old = TokenService("o" * 40, "k1", {})
    token, _ = old.issue("access", uuid.uuid4(), session_id=uuid.uuid4())
    assert _tokens().verify(token, "access").kind == "access"


@pytest.mark.parametrize("case", ["expired", "unknown_kid", "bad_signature", "none_alg", "junk"])
def test_bad_tokens_are_refused(case: str) -> None:
    svc = _tokens()
    user = str(uuid.uuid4())
    now = int(datetime.now(UTC).timestamp())
    claims = {"typ": "access", "sub": user, "sid": user, "iat": now, "exp": now + 60}
    if case == "expired":
        token, _ = svc.issue(
            "access", uuid.uuid4(), session_id=uuid.uuid4(),
            now=datetime.now(UTC) - timedelta(hours=1),
        )  # fmt: skip
    elif case == "unknown_kid":
        token = jwt.encode(claims, "s" * 40, algorithm="HS256", headers={"kid": "k9"})
    elif case == "bad_signature":
        token = jwt.encode(claims, "x" * 40, algorithm="HS256", headers={"kid": "k2"})
    elif case == "none_alg":
        token = jwt.encode(claims, None, algorithm="none", headers={"kid": "k2"})
    else:
        token = "not.a.token"
    with pytest.raises(TokenError):
        svc.verify(token, "access")


def test_opaque_tokens_are_random_and_hashed() -> None:
    a, b = new_opaque_token(), new_opaque_token()
    assert a != b and len(a) >= 43
    assert hash_opaque_token(a) == hash_opaque_token(a) != hash_opaque_token(b)


# --- TOTP --------------------------------------------------------------------------------


def test_totp_accepts_drift_and_refuses_replay() -> None:
    secret = pyotp.random_base32()
    now = 1_800_000_000.0
    totp = pyotp.TOTP(secret)
    step = int(now // 30)
    assert matching_step(secret, totp.at(now), None, now) == step
    assert matching_step(secret, totp.at(now - 30), None, now) == step - 1
    assert matching_step(secret, totp.at(now + 30), None, now) == step + 1
    assert matching_step(secret, totp.at(now - 90), None, now) is None
    assert matching_step(secret, totp.at(now), step, now) is None  # already used
    assert matching_step(secret, totp.at(now + 30), step, now) == step + 1
    assert matching_step(secret, "12345", None, now) is None
    assert matching_step(secret, "abcdef", None, now) is None


def test_recovery_codes_and_uri() -> None:
    codes = new_recovery_codes()
    assert len(codes) == len(set(codes)) == 10
    assert all(len(c) == 11 and c[5] == "-" for c in codes)
    assert hash_recovery_code(codes[0]) == hash_recovery_code(codes[0].upper().replace("-", " "))
    from app.core.security.totp import new_secret

    secret = new_secret()
    assert len(secret) == 32
    uri = provisioning_uri(secret, "a@crest.test")
    assert uri.startswith("otpauth://totp/IntelBook:") and "issuer=IntelBook" in uri


# --- Rate limits and settings ------------------------------------------------------------


def test_rate_limiter_sliding_window() -> None:
    limiter = RateLimiter(limit=3, window_seconds=60)
    assert [limiter.hit("k", now=t) for t in (0, 1, 2, 3)] == [True, True, True, False]
    assert limiter.hit("other", now=3)
    assert limiter.hit("k", now=61)  # the first hit has left the window
    with pytest.raises(AppError) as exc:
        for _ in range(5):
            limiter.check("burst")
    assert exc.value.status_code == 429
    assert exc.value.headers == {"Retry-After": "60"}


def test_prod_settings_require_real_auth_keys(tmp_path: Path) -> None:
    values: dict[str, object] = {
        "environment": "prod",
        "database_url": "postgresql+asyncpg://ib_app:x@db.example/postgres",
        "signed_url_secret": "x" * 40,
    }
    with pytest.raises(ValidationError, match="IB_JWT_SECRET"):
        make_settings(tmp_path, **values)
    values["jwt_secret"] = "j" * 40
    with pytest.raises(ValidationError, match="IB_FIELD_ENCRYPTION_KEY"):
        make_settings(tmp_path, **values)
    values["field_encryption_key"] = _key()
    with pytest.raises(ValidationError, match="IB_PAN_HASH_KEY"):
        make_settings(tmp_path, **values)
    values["pan_hash_key"] = _key()
    with pytest.raises(ValidationError, match="IB_COOKIE_SECURE"):
        make_settings(tmp_path, **values, cookie_secure=False)
    with pytest.raises(ValidationError, match="console email"):
        make_settings(tmp_path, **values)
    settings = make_settings(tmp_path)
    assert settings.cookie_secure is True
    assert settings.jwt_secret.startswith("dev-only")
