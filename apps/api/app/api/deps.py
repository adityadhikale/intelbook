"""Shared route dependencies: access markers, the current user and integration providers.

Default deny (PLAN.md §5, §16): every route must declare its access with exactly one of
`public()` or `require_role(...)`. The startup check in app/api/route_guard.py refuses to start
the app if any route declares neither.

`require_role(minimum)` authenticates the bearer access token against the database on every
request (session live, user active) and compares the role stored in the database, never the
token's role claim. It returns the caller's AuthContext:

    async def endpoint(auth: Annotated[AuthContext, require_role(Role.ANALYST)]) -> ...
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.logging import request_id_var
from app.core.ratelimit import RateLimiter
from app.core.roles import ROLE_RANK, Role, role_allows
from app.core.security.pan import PanGuard
from app.db.session import get_db
from app.services.auth import AuthContext, AuthServices, RequestInfo, authenticate
from app.services.email import EmailSender
from app.storage.file_store import FileStore

__all__ = ["ROLE_RANK", "AuthContext", "Role", "public", "require_role", "role_allows"]

ACCESS_ATTR = "__ib_access__"
PUBLIC = "public"

DbSession = Annotated[AsyncSession, Depends(get_db)]


def public() -> Any:
    """Marks a route as open to anyone (login, health). Use sparingly."""

    async def _public() -> None:
        return None

    setattr(_public, ACCESS_ATTR, PUBLIC)
    return Depends(_public)


def _bearer(request: Request) -> str:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AppError(
            401,
            "Not authenticated.",
            [{"code": "NO_TOKEN"}],
            headers={"WWW-Authenticate": "Bearer"},
        )
    return token.strip()


def limit_user(request: Request, auth: AuthContext, name: str) -> None:
    """429 once this user is over the rate limit `name` (main.py)."""
    limiter: RateLimiter = request.app.state.rate_limits[name]
    limiter.check(f"user:{auth.user.id}")


def require_role(minimum: Role) -> Any:
    """Allows the route for signed-in users whose role is at least `minimum`."""

    # The token is a dependency listed before the database, so a request without one is
    # refused with 401 before any database work.
    async def _require_role(
        request: Request,
        token: Annotated[str, Depends(_bearer)],
        db: DbSession,
    ) -> AuthContext:
        auth = await authenticate(db, get_auth_services(request), token)
        # Before the role check, so requests that are refused count too (PLAN.md §22.8).
        limit_user(request, auth, "user")
        if not role_allows(auth.role, minimum):
            raise AppError(403, "You do not have access to this.", [{"code": "FORBIDDEN"}])
        # Admin powers need a session that passed MFA (PLAN.md §5.1: MFA mandatory for Admins).
        if minimum == Role.ADMIN and (
            not auth.user.mfa_enabled or auth.session.mfa_verified_at is None
        ):
            raise AppError(
                403, "Sign in with your MFA code to use Admin tools.", [{"code": "MFA_REQUIRED"}]
            )
        request.state.auth = auth
        return auth

    setattr(_require_role, ACCESS_ATTR, minimum)
    return Depends(_require_role)


def access_of(call: Callable[..., Any] | None) -> str | None:
    value = getattr(call, ACCESS_ATTR, None)
    return str(value) if value is not None else None


def get_auth_services(request: Request) -> AuthServices:
    services: AuthServices = request.app.state.auth
    return services


def request_info(request: Request) -> RequestInfo:
    """Who is calling from where, for the audit log. The IP is set by the server's proxy
    header handling (uvicorn --proxy-headers), never read from headers here."""
    host = request.client.host if request.client else None
    try:
        ip = ipaddress.ip_address(host).compressed if host else None
    except ValueError:
        ip = None  # e.g. a test client or a Unix socket
    return RequestInfo(
        ip_address=ip,
        user_agent=(request.headers.get("user-agent") or "")[:512] or None,
        request_id=request_id_var.get(),
    )


def get_email_sender(request: Request) -> EmailSender:
    sender: EmailSender = request.app.state.email_sender
    return sender


def get_pan_guard(request: Request) -> PanGuard:
    guard: PanGuard = request.app.state.pan
    return guard


def get_file_store(request: Request) -> FileStore:
    store: FileStore = request.app.state.file_store
    return store
