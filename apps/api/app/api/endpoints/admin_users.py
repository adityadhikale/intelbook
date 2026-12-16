"""Admin → Users (PLAN.md §17 admin table, M1). Admin only."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, get_auth_services, request_info, require_role
from app.api.endpoints.auth import Email
from app.api.schemas import OUT, AdminUserOut, ApiModel, Envelope, RevokedOut
from app.core.envelope import ok
from app.models.user import User
from app.services import auth as service

router = APIRouter(prefix="/admin/users", tags=["admin"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
Name = Annotated[str, Field(min_length=1, max_length=200)]


class InviteBody(ApiModel):
    email: Email
    full_name: Name
    role: Role


class DeleteBody(ApiModel):
    confirm_email: Annotated[str, Field(min_length=1, max_length=320)]


class UpdateBody(ApiModel):
    full_name: Name | None = None
    role: Role | None = None
    is_active: bool | None = None


def _production(request: Request) -> bool:
    return bool(request.app.state.settings.environment == "prod")


def admin_user_view(user: User, production: bool) -> dict[str, Any]:
    return {
        "id": str(user.id),
        "email": user.email,
        "fullName": user.full_name,
        "role": user.role,
        "isActive": user.is_active,
        "mfaEnabled": user.mfa_enabled,
        "invitePending": user.password_hash is None,
        "invitedAt": user.invited_at.isoformat() if user.invited_at else None,
        "lastLoginAt": user.last_login_at.isoformat() if user.last_login_at else None,
        "locked": user.locked_until is not None and user.locked_until > datetime.now(UTC),
        "createdAt": user.created_at.isoformat() if user.created_at else None,
        "deletable": user.password_hash is None or not production,
    }


@router.get("", response_model=Envelope[list[AdminUserOut]], **OUT)
async def list_users(auth: Admin, request: Request, db: DbSession) -> Any:
    production = _production(request)
    return ok([admin_user_view(u, production) for u in await service.list_users(db)])


@router.post("", status_code=201, response_model=Envelope[AdminUserOut], **OUT)
async def invite(body: InviteBody, auth: Admin, request: Request, db: DbSession) -> Any:
    if body.role == Role.ADMIN:
        service.require_recent_mfa(auth)  # inviting an Admin grants Admin, like a role change
    user = await service.invite_user(
        db, get_auth_services(request), request_info(request), auth.user,
        body.email.strip(), body.full_name.strip(), body.role,
    )  # fmt: skip
    return ok(admin_user_view(user, _production(request)), "Invitation sent.")


@router.put("/{user_id}", response_model=Envelope[AdminUserOut], **OUT)
async def update(
    user_id: uuid.UUID, body: UpdateBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    user = await service.update_user(
        db, get_auth_services(request), request_info(request), auth, user_id,
        full_name=body.full_name.strip() if body.full_name else None,
        role=body.role, is_active=body.is_active,
    )  # fmt: skip
    return ok(admin_user_view(user, _production(request)), "User updated.")


@router.post("/{user_id}/resend-invite", response_model=Envelope[None], **OUT)
async def resend_invite(user_id: uuid.UUID, auth: Admin, request: Request, db: DbSession) -> Any:
    await service.resend_invite(db, get_auth_services(request), request_info(request), auth,
                                user_id)  # fmt: skip
    return ok(None, "Invitation sent again.")


@router.post("/{user_id}/reset-link", response_model=Envelope[None], **OUT)
async def reset_link(user_id: uuid.UUID, auth: Admin, request: Request, db: DbSession) -> Any:
    await service.send_reset_link(db, get_auth_services(request), request_info(request), auth,
                                  user_id)  # fmt: skip
    return ok(None, "Reset link sent.")


@router.post("/{user_id}/mfa-reset", response_model=Envelope[None], **OUT)
async def mfa_reset(user_id: uuid.UUID, auth: Admin, request: Request, db: DbSession) -> Any:
    await service.reset_mfa(db, get_auth_services(request), request_info(request), auth, user_id)
    return ok(None, "MFA reset. The user sets it up again at next sign-in (Admins by email link).")


@router.post("/{user_id}/delete", response_model=Envelope[None], **OUT)
async def delete(
    user_id: uuid.UUID, body: DeleteBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    await service.delete_user(
        db, request_info(request), auth, user_id,
        confirm_email=body.confirm_email, production=_production(request),
    )  # fmt: skip
    return ok(None, "User deleted.")


@router.post("/{user_id}/revoke-sessions", response_model=Envelope[RevokedOut], **OUT)
async def revoke_sessions(user_id: uuid.UUID, auth: Admin, request: Request, db: DbSession) -> Any:
    count = await service.revoke_user_sessions(db, request_info(request), auth, user_id)
    return ok({"sessionsRevoked": count}, "Sessions ended.")
