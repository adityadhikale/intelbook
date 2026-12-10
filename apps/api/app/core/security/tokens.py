"""Signed tokens (JWT, HS256 with `kid`) and opaque one-time tokens (PLAN.md M1).

JWT kinds, told apart by the `typ` claim so one can never stand in for another:
  access        15 minutes; sub (user id), sid (session id), role (a UI hint only)
  mfa_ticket    5 minutes; proves the password step passed, for POST /auth/mfa/verify
  enroll_ticket 15 minutes; lets a user who must enrol MFA reach /auth/mfa/enroll|confirm

Opaque tokens (refresh, invite, reset) are 32 random bytes; only their SHA-256 is stored.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import jwt

ALGORITHM = "HS256"
ACCESS_TTL = timedelta(minutes=15)
MFA_TICKET_TTL = timedelta(minutes=5)
ENROLL_TICKET_TTL = timedelta(minutes=15)
TokenKind = Literal["access", "mfa_ticket", "enroll_ticket"]
_TTL: dict[TokenKind, timedelta] = {
    "access": ACCESS_TTL,
    "mfa_ticket": MFA_TICKET_TTL,
    "enroll_ticket": ENROLL_TICKET_TTL,
}


class TokenError(Exception):
    pass


@dataclass(frozen=True)
class TokenClaims:
    kind: TokenKind
    user_id: uuid.UUID
    session_id: uuid.UUID | None
    role: str | None
    issued_at: datetime
    expires_at: datetime
    binding: str | None = None


class TokenService:
    def __init__(self, secret: str, kid: str, old_secrets: Mapping[str, str]) -> None:
        self._kid = kid
        self._secrets = {**old_secrets, kid: secret}
        self._secret = secret

    def issue(
        self,
        kind: TokenKind,
        user_id: uuid.UUID,
        *,
        session_id: uuid.UUID | None = None,
        role: str | None = None,
        binding: str | None = None,
        now: datetime | None = None,
    ) -> tuple[str, datetime]:
        """`binding`: a value the verifier compares with current state (tickets carry a
        fingerprint of the password hash, so any password change ends them at once)."""
        issued = (now or datetime.now(UTC)).replace(microsecond=0)
        expires = issued + _TTL[kind]
        claims: dict[str, Any] = {
            "typ": kind,
            "sub": str(user_id),
            "iat": int(issued.timestamp()),
            "exp": int(expires.timestamp()),
            "jti": secrets.token_hex(8),
        }
        if session_id is not None:
            claims["sid"] = str(session_id)
        if role is not None:
            claims["role"] = role
        if binding is not None:
            claims["bnd"] = binding
        token = jwt.encode(claims, self._secret, algorithm=ALGORITHM, headers={"kid": self._kid})
        return token, expires

    def verify(self, token: str, kind: TokenKind) -> TokenClaims:
        try:
            kid = jwt.get_unverified_header(token).get("kid")
            secret = self._secrets.get(kid) if isinstance(kid, str) else None
            if secret is None:
                raise TokenError("Unknown signing key")
            claims = jwt.decode(
                token,
                secret,
                algorithms=[ALGORITHM],
                options={"require": ["typ", "sub", "iat", "exp"]},
            )
            if claims["typ"] != kind:
                raise TokenError("Wrong token type")
            session = claims.get("sid")
            if kind == "access" and not session:
                raise TokenError("Access token has no session")
            return TokenClaims(
                kind=kind,
                user_id=uuid.UUID(claims["sub"]),
                session_id=uuid.UUID(session) if session else None,
                role=claims.get("role"),
                issued_at=datetime.fromtimestamp(claims["iat"], UTC),
                expires_at=datetime.fromtimestamp(claims["exp"], UTC),
                binding=claims.get("bnd"),
            )
        except TokenError:
            raise
        except (jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise TokenError("Token is not valid") from exc


def new_opaque_token() -> str:
    return secrets.token_urlsafe(32)


def hash_opaque_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
