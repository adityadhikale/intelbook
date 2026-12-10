"""Shared route dependencies: roles, access markers and integration providers.

Default deny (PLAN.md §5, §16): every route must declare its access with exactly one of
`public()` or `require_role(...)`. The startup check in app/api/route_guard.py refuses to start
the app if any route declares neither.
"""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum
from typing import Any

from fastapi import Depends, Request

from app.core.errors import AppError
from app.services.email import EmailSender
from app.storage.file_store import FileStore

ACCESS_ATTR = "__ib_access__"
PUBLIC = "public"


class Role(StrEnum):
    VIEWER = "viewer"
    ANALYST = "analyst"
    ADMIN = "admin"


ROLE_RANK = {Role.VIEWER: 1, Role.ANALYST: 2, Role.ADMIN: 3}


def role_allows(user_role: Role, minimum: Role) -> bool:
    """`require_role(Role.ANALYST)` admits Analysts and Admins; ADMIN admits Admins only."""
    return ROLE_RANK[user_role] >= ROLE_RANK[minimum]


def public() -> Any:
    """Marks a route as open to anyone (login, health). Use sparingly."""

    async def _public() -> None:
        return None

    setattr(_public, ACCESS_ATTR, PUBLIC)
    return Depends(_public)


def require_role(minimum: Role) -> Any:
    """Allows the route for users whose role is at least `minimum`.

    Authentication arrives in Phase 0 step 5. Until then no request can be authenticated, so
    every role-protected route answers 401.
    """

    async def _require_role(request: Request) -> None:
        raise AppError(401, "Not authenticated.")

    setattr(_require_role, ACCESS_ATTR, minimum)
    return Depends(_require_role)


def access_of(call: Callable[..., Any] | None) -> str | None:
    value = getattr(call, ACCESS_ATTR, None)
    return str(value) if value is not None else None


def get_email_sender(request: Request) -> EmailSender:
    sender: EmailSender = request.app.state.email_sender
    return sender


def get_file_store(request: Request) -> FileStore:
    store: FileStore = request.app.state.file_store
    return store
