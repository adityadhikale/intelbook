"""Authentication endpoints (PLAN.md §17 auth table, M1).

The access token goes in the response body (the web app keeps it in memory). The refresh
token goes in an HTTP-only, Secure, SameSite=Strict cookie limited to the auth path.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Request, Response
from pydantic import Field

from app.api.deps import (
    AuthContext,
    DbSession,
    Role,
    get_auth_services,
    public,
    request_info,
    require_role,
)
from app.api.schemas import (
    OUT,
    ApiModel,
    EnrollmentConfirmedOut,
    EnrollmentOut,
    Envelope,
    MeOut,
    OwnSessionOut,
    SessionOut,
    SignInOut,
)
from app.core.envelope import error_response, ok
from app.core.errors import AppError
from app.core.ratelimit import RateLimiter
from app.core.roles import permissions_for
from app.router_paths import AUTH_PATH
from app.services import auth as service

router = APIRouter(prefix="/auth", tags=["auth"])

REFRESH_COOKIE = "ib_refresh"
# A hint for the web app's page middleware that a session may exist (the refresh cookie is
# only sent to the auth path). It holds no secret and grants nothing; the API is the gate.
# Lax, so a link to IntelBook from an email still sees it.
SESSION_HINT_COOKIE = "ib_session"


def _limiter(request: Request, name: str) -> RateLimiter:
    """Per-app limiters (set up in create_app): `login` and `token`, 10 per minute each."""
    limiter: RateLimiter = request.app.state.rate_limits[name]
    return limiter


Email = Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")]
Password = Annotated[str, Field(min_length=1, max_length=256)]
Token = Annotated[str, Field(min_length=10, max_length=512)]
Code = Annotated[str, Field(min_length=6, max_length=32)]
Signed = Annotated[AuthContext, require_role(Role.VIEWER)]


class LoginBody(ApiModel):
    email: Email
    password: Password


class MfaVerifyBody(ApiModel):
    mfa_ticket: Token
    code: Code


class TokenPasswordBody(ApiModel):
    token: Token
    password: Password


class ChangePasswordBody(ApiModel):
    current_password: Password
    new_password: Password


class EnrollBody(ApiModel):
    enrollment_ticket: Token | None = None


class ConfirmBody(ApiModel):
    code: Code
    enrollment_ticket: Token | None = None


def _ip_key(request: Request) -> str:
    return f"ip:{request.client.host if request.client else '-'}"


def user_view(user: Any) -> dict[str, Any]:
    return {
        "id": str(user.id),
        "email": user.email,
        "fullName": user.full_name,
        "role": user.role,
        "mfaEnabled": user.mfa_enabled,
    }


def _set_refresh_cookie(request: Request, response: Response, token: str) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        token,
        max_age=int(service.REFRESH_TTL.total_seconds()),
        path=AUTH_PATH,
        httponly=True,
        secure=request.app.state.settings.cookie_secure,
        samesite="strict",
    )
    response.set_cookie(
        SESSION_HINT_COOKIE,
        "1",
        max_age=int(service.REFRESH_TTL.total_seconds()),
        path="/",
        httponly=True,
        secure=request.app.state.settings.cookie_secure,
        samesite="lax",
    )


def _clear_refresh_cookie(request: Request, response: Response) -> None:
    secure = request.app.state.settings.cookie_secure
    response.delete_cookie(
        REFRESH_COOKIE, path=AUTH_PATH, httponly=True, secure=secure, samesite="strict"
    )
    response.delete_cookie(
        SESSION_HINT_COOKIE, path="/", httponly=True, secure=secure, samesite="lax"
    )


def _session_body(request: Request, response: Response, issued: service.IssuedSession) -> Any:
    _set_refresh_cookie(request, response, issued.refresh_token)
    return {
        "accessToken": issued.access_token,
        "tokenType": "Bearer",
        "expiresAt": issued.access_expires_at.isoformat(),
        "user": user_view(issued.user),
    }


def _sign_in_body(request: Request, response: Response, result: service.SignInResult) -> Any:
    if result.kind == "session" and result.session is not None:
        return _session_body(request, response, result.session)
    expires = result.ticket_expires_at.isoformat() if result.ticket_expires_at else None
    if result.kind == "mfa_required":
        return {"mfaRequired": True, "mfaTicket": result.ticket, "expiresAt": expires}
    return {"mfaEnrollmentRequired": True, "enrollmentTicket": result.ticket, "expiresAt": expires}


@router.post("/token", dependencies=[public()], response_model=Envelope[SignInOut], **OUT)
async def token(body: LoginBody, request: Request, response: Response, db: DbSession) -> Any:
    _limiter(request, "login").check(_ip_key(request), f"email:{body.email.lower()}")
    result = await service.login(
        db, get_auth_services(request), request_info(request), body.email, body.password
    )
    return ok(_sign_in_body(request, response, result))


@router.post("/mfa/verify", dependencies=[public()], response_model=Envelope[SessionOut], **OUT)
async def mfa_verify(
    body: MfaVerifyBody, request: Request, response: Response, db: DbSession
) -> Any:
    _limiter(request, "token").check(_ip_key(request))
    issued = await service.verify_mfa(
        db, get_auth_services(request), request_info(request), body.mfa_ticket, body.code
    )
    return ok(_session_body(request, response, issued))


@router.post("/refresh", dependencies=[public()], response_model=Envelope[SessionOut], **OUT)
async def refresh(
    request: Request,
    response: Response,
    db: DbSession,
    ib_refresh: Annotated[str | None, Cookie()] = None,
) -> Any:
    try:
        issued = await service.refresh(
            db, get_auth_services(request), request_info(request), ib_refresh
        )
    except AppError as exc:
        # A refused refresh also drops the cookie, so the browser stops sending it.
        failed = error_response(exc.status_code, exc.message, exc.errors, exc.headers)
        _clear_refresh_cookie(request, failed)
        return failed
    return ok(_session_body(request, response, issued))


@router.post("/logout", response_model=Envelope[None], **OUT)
async def logout(auth: Signed, request: Request, response: Response, db: DbSession) -> Any:
    await service.logout(db, request_info(request), auth)
    _clear_refresh_cookie(request, response)
    return ok(None, "Signed out.")


@router.get("/me", response_model=Envelope[MeOut], **OUT)
async def me(auth: Signed, db: DbSession) -> Any:
    return ok(
        {
            **user_view(auth.user),
            "sessionId": str(auth.session.id),
            "permissions": permissions_for(auth.role),
            "idleTimeoutMinutes": await service.idle_minutes(db),
        }
    )


@router.post("/invite/accept", dependencies=[public()], response_model=Envelope[SignInOut], **OUT)
async def accept_invite(
    body: TokenPasswordBody, request: Request, response: Response, db: DbSession
) -> Any:
    _limiter(request, "token").check(_ip_key(request))
    result = await service.accept_invite(
        db, get_auth_services(request), request_info(request), body.token, body.password
    )
    return ok(_sign_in_body(request, response, result))


@router.post(
    "/password/reset", dependencies=[public()], response_model=Envelope[SignInOut | None], **OUT
)
async def password_reset(
    body: TokenPasswordBody, request: Request, response: Response, db: DbSession
) -> Any:
    _limiter(request, "token").check(_ip_key(request))
    result = await service.reset_password(
        db, get_auth_services(request), request_info(request), body.token, body.password
    )
    if result is not None:  # an Admin whose MFA was reset goes on to enrolment
        return ok(_sign_in_body(request, response, result), "Password set. Now set up MFA.")
    return ok(None, "Password set. Sign in with your new password.")


@router.post("/password/change", response_model=Envelope[None], **OUT)
async def password_change(
    body: ChangePasswordBody, auth: Signed, request: Request, db: DbSession
) -> Any:
    _limiter(request, "token").check(f"user:{auth.user.id}")
    await service.change_password(
        db, request_info(request), auth, body.current_password, body.new_password
    )
    return ok(None, "Password changed.")


async def _optional_auth(request: Request, db: DbSession) -> AuthContext | None:
    """Signed-in user if a bearer token is sent; enrolment may instead use a ticket."""
    if not request.headers.get("authorization"):
        return None
    return await service.authenticate(
        db, get_auth_services(request), request.headers["authorization"].partition(" ")[2]
    )


@router.post("/mfa/enroll", dependencies=[public()], response_model=Envelope[EnrollmentOut], **OUT)
async def mfa_enroll(body: EnrollBody, request: Request, db: DbSession) -> Any:
    svc = get_auth_services(request)
    auth = await _optional_auth(request, db)
    user, _ = await service.enrollment_user(db, svc, auth, body.enrollment_ticket)
    enrollment = await service.start_enrollment(db, svc, user)
    return ok({"secret": enrollment.secret, "otpauthUri": enrollment.otpauth_uri})


@router.post(
    "/mfa/confirm", dependencies=[public()], response_model=Envelope[EnrollmentConfirmedOut], **OUT
)
async def mfa_confirm(
    body: ConfirmBody, request: Request, response: Response, db: DbSession
) -> Any:
    _limiter(request, "token").check(_ip_key(request))
    svc = get_auth_services(request)
    auth = await _optional_auth(request, db)
    user, auth = await service.enrollment_user(db, svc, auth, body.enrollment_ticket)
    confirmed = await service.confirm_enrollment(
        db, svc, request_info(request), user, auth, body.code
    )
    data: dict[str, Any] = {"recoveryCodes": confirmed.recovery_codes}
    if confirmed.session is not None:
        data |= _session_body(request, response, confirmed.session)
    return ok(data, "MFA is set up. Keep the recovery codes somewhere safe.")


@router.get("/sessions", response_model=Envelope[list[OwnSessionOut]], **OUT)
async def sessions(auth: Signed, db: DbSession) -> Any:
    rows = await service.list_sessions(db, auth)
    return ok(
        [
            {
                "id": str(s.id),
                "createdAt": s.created_at.isoformat(),
                "lastSeenAt": s.last_seen_at.isoformat(),
                "ipAddress": str(s.ip_address) if s.ip_address else None,
                "userAgent": s.user_agent,
                "current": s.id == auth.session.id,
            }
            for s in rows
        ]
    )


@router.delete("/sessions/{session_id}", response_model=Envelope[None], **OUT)
async def revoke_session(
    session_id: uuid.UUID, auth: Signed, request: Request, db: DbSession
) -> Any:
    await service.revoke_own_session(db, request_info(request), auth, session_id)
    return ok(None, "Session ended.")
