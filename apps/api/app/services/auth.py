"""In-house authentication and user administration (PLAN.md §5.1, M1, §22.1-22.2).

Every function takes the request's database session, does its work, writes the audit event
last and commits. Failures that must leave a trace (wrong password, wrong MFA code, token
reuse) commit their audit row before raising.
"""

from __future__ import annotations

import hashlib
import hmac
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import any_, func, literal, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.roles import Role
from app.core.security.crypto import CryptoError, FieldCipher
from app.core.security.passwords import (
    PasswordPolicyError,
    check_password_policy,
    hash_password,
    verify_password,
)
from app.core.security.tokens import (
    TokenError,
    TokenService,
    hash_opaque_token,
    new_opaque_token,
)
from app.core.security.totp import (
    hash_recovery_code,
    is_totp_code,
    matching_step,
    new_recovery_codes,
    new_secret,
    provisioning_uri,
)
from app.models.setting import Setting
from app.models.user import User, UserSession
from app.services.audit import AuditEvent, write_audit
from app.services.email import EmailMessage, EmailSender, EmailSendError

MAX_FAILED_LOGINS = 5
LOCK_DURATION = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=7)
ABSOLUTE_SESSION = timedelta(hours=12)
DEFAULT_IDLE_MINUTES = 120
INVITE_TTL = timedelta(hours=72)
RESET_TTL = timedelta(hours=1)
RECENT_MFA = timedelta(hours=12)
LAST_SEEN_EVERY = timedelta(seconds=60)

BAD_LOGIN = "Email or password is incorrect."
LOCKED = "Account locked for 15 minutes."
NOT_AUTHENTICATED = "Not authenticated."
SESSION_EXPIRED = "Your session expired. Please sign in again."


# --- Context and results -----------------------------------------------------------------


@dataclass(frozen=True)
class RequestInfo:
    ip_address: str | None = None
    user_agent: str | None = None
    request_id: str | None = None


@dataclass(frozen=True)
class AuthContext:
    user: User
    session: UserSession

    @property
    def role(self) -> Role:
        return Role(self.user.role)


@dataclass(frozen=True)
class IssuedSession:
    user: User
    session_id: uuid.UUID
    access_token: str
    access_expires_at: datetime
    refresh_token: str


@dataclass(frozen=True)
class SignInResult:
    """What the password step (or invite acceptance) leads to."""

    kind: Literal["session", "mfa_required", "enrollment_required"]
    session: IssuedSession | None = None
    ticket: str | None = None
    ticket_expires_at: datetime | None = None


@dataclass(frozen=True)
class Enrollment:
    secret: str
    otpauth_uri: str


@dataclass(frozen=True)
class EnrollmentConfirmed:
    recovery_codes: list[str]
    session: IssuedSession | None = None


@dataclass
class AuthServices:
    tokens: TokenService
    cipher: FieldCipher
    email: EmailSender
    web_origin: str


def _now() -> datetime:
    return datetime.now(UTC)


def _event(
    ctx: RequestInfo,
    event_type: str,
    *,
    user: User | None = None,
    actor_id: uuid.UUID | None = None,
    session_id: uuid.UUID | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    reason: str | None = None,
    by_system: bool = False,
) -> AuditEvent:
    """`by_system`: no signed-in actor (the create-admin command); otherwise the actor is
    `actor_id`, or the user themself."""
    actor = actor_id if actor_id is not None else (user.id if user else None)
    if by_system:
        actor = None
    return AuditEvent(
        event_type=event_type,
        entity_type="user",
        entity_id=user.id if user else None,
        user_id=actor,
        before_state=before,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
        session_id=session_id,
    )


async def _audit_and_commit(db: AsyncSession, event: AuditEvent) -> None:
    await write_audit(db, event)
    await db.commit()


def _policy(password: str, email: str) -> None:
    try:
        check_password_policy(password, email)
    except PasswordPolicyError as exc:
        raise AppError(
            422, str(exc), [{"code": "PASSWORD_POLICY", "field": "password", "detail": str(exc)}]
        ) from exc


async def idle_minutes(db: AsyncSession) -> int:
    value = (
        await db.execute(select(Setting.value).where(Setting.key == "idle_timeout_minutes"))
    ).scalar_one_or_none()
    return int(value) if isinstance(value, int | float) and value > 0 else DEFAULT_IDLE_MINUTES


# --- Sessions ----------------------------------------------------------------------------


async def _issue_session(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, user: User, *, mfa: bool
) -> IssuedSession:
    now = _now()
    refresh = new_opaque_token()
    session = UserSession(
        user_id=user.id,
        refresh_token_hash=hash_opaque_token(refresh),
        created_at=now,
        last_seen_at=now,
        expires_at=now + REFRESH_TTL,
        mfa_verified_at=now if mfa else None,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
    )
    db.add(session)
    user.last_login_at = now
    user.failed_login_count = 0
    user.locked_until = None
    await db.flush()
    access, expires = svc.tokens.issue("access", user.id, session_id=session.id, role=user.role)
    return IssuedSession(user, session.id, access, expires, refresh)


async def _revoke_sessions(
    db: AsyncSession, user_id: uuid.UUID, reason: str, *, except_id: uuid.UUID | None = None
) -> int:
    stmt = (
        update(UserSession)
        .where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
        .values(revoked_at=_now(), revoke_reason=reason)
    )
    if except_id is not None:
        stmt = stmt.where(UserSession.id != except_id)
    result = await db.execute(stmt)
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def _sign_in(
    db: AsyncSession,
    svc: AuthServices,
    ctx: RequestInfo,
    user: User,
    *,
    via_link: bool = False,
    first: AuditEvent | None = None,
) -> SignInResult:
    """After the password is accepted: MFA ticket, enrolment ticket or a session.

    An Admin without MFA may enrol only straight after an emailed link (invitation or reset);
    a password alone never lets anyone choose the second factor of an Admin account.

    `first` is an audit event of the caller (e.g. PASSWORD_SET); it is written here, after
    every other change, so audit rows stay the last writes before the commit.
    """
    if user.mfa_enabled:
        ticket, expires = svc.tokens.issue("mfa_ticket", user.id, binding=_ticket_binding(user))
        if first:
            await write_audit(db, first)
        await db.commit()
        return SignInResult("mfa_required", ticket=ticket, ticket_expires_at=expires)
    if user.role == Role.ADMIN:
        if not via_link:
            await _audit_and_commit(
                db, _event(ctx, "LOGIN_FAIL", user=user, reason="mfa setup link required")
            )
            raise AppError(
                403,
                "MFA must be set up first. Ask another Admin to send you a reset link.",
                [{"code": "MFA_SETUP_LINK_REQUIRED"}],
            )
        ticket, expires = svc.tokens.issue("enroll_ticket", user.id, binding=_ticket_binding(user))
        if first:
            await write_audit(db, first)
        await db.commit()
        return SignInResult("enrollment_required", ticket=ticket, ticket_expires_at=expires)
    issued = await _issue_session(db, svc, ctx, user, mfa=False)
    if first:
        await write_audit(db, first)
    await _audit_and_commit(db, _event(ctx, "LOGIN", user=user, session_id=issued.session_id))
    return SignInResult("session", session=issued)


async def _count_failure(
    db: AsyncSession, ctx: RequestInfo, user: User, event_type: str, reason: str
) -> None:
    """Count a failed password or MFA attempt; the fifth locks the account. Commits."""
    now = _now()
    count = (
        await db.execute(
            update(User)
            .where(User.id == user.id)
            .values(failed_login_count=User.failed_login_count + 1)
            .returning(User.failed_login_count)
        )
    ).scalar_one()
    if count >= MAX_FAILED_LOGINS:
        await db.execute(
            update(User)
            .where(User.id == user.id)
            .values(failed_login_count=0, locked_until=now + LOCK_DURATION)
        )
        await write_audit(db, _event(ctx, event_type, user=user, reason=reason))
        await _audit_and_commit(db, _event(ctx, "LOGIN_LOCKED", user=user))
        raise AppError(423, LOCKED, [{"code": "ACCOUNT_LOCKED"}])
    await _audit_and_commit(db, _event(ctx, event_type, user=user, reason=reason))


def _locked(user: User) -> bool:
    return user.locked_until is not None and user.locked_until > _now()


async def login(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, email: str, password: str
) -> SignInResult:
    # The row lock makes the lockout check and the failure count one step for concurrent tries.
    user = (
        await db.execute(select(User).where(User.email == email).with_for_update())
    ).scalar_one_or_none()
    if user is None:
        await verify_password(password, None)
        await _audit_and_commit(
            db,
            AuditEvent(
                event_type="LOGIN_FAIL",
                entity_type="user",
                after_state={"email": email},
                reason="unknown email",
                ip_address=ctx.ip_address,
                user_agent=ctx.user_agent,
                request_id=ctx.request_id,
            ),
        )
        raise AppError(401, BAD_LOGIN, [{"code": "BAD_CREDENTIALS"}])
    if _locked(user):
        await verify_password(password, None)
        raise AppError(423, LOCKED, [{"code": "ACCOUNT_LOCKED"}])
    if not user.is_active or user.password_hash is None:
        await verify_password(password, None)
        reason = "inactive" if not user.is_active else "invitation not accepted"
        await _audit_and_commit(db, _event(ctx, "LOGIN_FAIL", user=user, reason=reason))
        raise AppError(401, BAD_LOGIN, [{"code": "BAD_CREDENTIALS"}])
    if not await verify_password(password, user.password_hash):
        await _count_failure(db, ctx, user, "LOGIN_FAIL", "wrong password")
        raise AppError(401, BAD_LOGIN, [{"code": "BAD_CREDENTIALS"}])
    # The failure count is cleared only when a session is issued; clearing it here would let
    # someone with the password guess MFA codes without ever being locked out.
    return await _sign_in(db, svc, ctx, user)


def _ticket_binding(user: User) -> str:
    """A fingerprint of the stored password hash. bcrypt salts every hash, so setting any
    password (even the same one) changes it and ends all earlier tickets."""
    return hashlib.sha256((user.password_hash or "").encode("utf-8")).hexdigest()[:32]


async def _user_from_ticket(
    db: AsyncSession, svc: AuthServices, ticket: str, kind: Literal["mfa_ticket", "enroll_ticket"]
) -> User:
    try:
        claims = svc.tokens.verify(ticket, kind)
    except TokenError as exc:
        raise AppError(
            401, "Your sign-in has expired. Please sign in again.", [{"code": "TICKET_INVALID"}]
        ) from exc
    user = await db.get(User, claims.user_id, with_for_update=True)
    if user is None or not user.is_active or user.password_hash is None:
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TICKET_INVALID"}])
    if kind == "enroll_ticket" and user.reset_token_hash is not None:
        # MFA was cleared again (MFA reset, promotion, create-admin) and a newer emailed link
        # is waiting: tickets from before it no longer count.
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TICKET_INVALID"}])
    if _locked(user):
        await db.commit()
        raise AppError(423, LOCKED, [{"code": "ACCOUNT_LOCKED"}])
    if claims.binding is None or not hmac.compare_digest(claims.binding, _ticket_binding(user)):
        # The password changed since the ticket was issued (reset, change, new link used).
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TICKET_INVALID"}])
    return user


async def _check_mfa_code(db: AsyncSession, svc: AuthServices, user: User, code: str) -> bool:
    """True if `code` is a fresh TOTP code or an unused recovery code (which is then spent)."""
    if user.mfa_secret_encrypted is None:
        return False
    code = code.strip()
    if is_totp_code(code):
        try:
            secret = svc.cipher.decrypt(user.mfa_secret_encrypted, f"mfa:{user.id}")
        except CryptoError:
            return False
        step = matching_step(secret, code, user.mfa_last_used_step)
        if step is None:
            return False
        claimed = await db.execute(
            update(User)
            .where(
                User.id == user.id,
                (User.mfa_last_used_step.is_(None)) | (User.mfa_last_used_step < step),
            )
            .values(mfa_last_used_step=step)
        )
        return bool(claimed.rowcount)  # type: ignore[attr-defined]
    digest = hash_recovery_code(code)
    spent = await db.execute(
        update(User)
        .where(User.id == user.id, literal(digest) == any_(User.mfa_recovery_hashes))
        .values(mfa_recovery_hashes=func.array_remove(User.mfa_recovery_hashes, digest))
    )
    return bool(spent.rowcount)  # type: ignore[attr-defined]


async def verify_mfa(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, ticket: str, code: str
) -> IssuedSession:
    user = await _user_from_ticket(db, svc, ticket, "mfa_ticket")
    if not user.mfa_enabled:
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TICKET_INVALID"}])
    if not await _check_mfa_code(db, svc, user, code):
        await _count_failure(db, ctx, user, "MFA_FAIL", "wrong code")
        raise AppError(401, "The code is not correct.", [{"code": "MFA_INVALID"}])
    await db.refresh(user)
    issued = await _issue_session(db, svc, ctx, user, mfa=True)
    await _audit_and_commit(db, _event(ctx, "LOGIN", user=user, session_id=issued.session_id))
    return issued


async def refresh(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, refresh_token: str | None
) -> IssuedSession:
    if not refresh_token:
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "NO_SESSION"}])
    now = _now()
    token_hash = hash_opaque_token(refresh_token)
    session = (
        await db.execute(select(UserSession).where(UserSession.refresh_token_hash == token_hash))
    ).scalar_one_or_none()
    if session is None:
        await _detect_reuse(db, ctx, token_hash)
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "NO_SESSION"}])
    user = await db.get(User, session.user_id)
    if session.revoked_at is not None or user is None:
        raise AppError(401, SESSION_EXPIRED, [{"code": "SESSION_EXPIRED"}])
    idle = timedelta(minutes=await idle_minutes(db))
    reason = None
    if not user.is_active:
        reason = "user inactive"
    elif now - session.created_at > ABSOLUTE_SESSION:
        reason = "absolute limit"
    elif now - session.last_seen_at > idle:
        reason = "idle"
    elif now > session.expires_at:
        reason = "expired"
    if reason:
        session.revoked_at, session.revoke_reason = now, reason
        await _audit_and_commit(
            db, _event(ctx, "SESSION_EXPIRED", user=user, session_id=session.id, reason=reason)
        )
        raise AppError(401, SESSION_EXPIRED, [{"code": "SESSION_EXPIRED"}])

    new_refresh = new_opaque_token()
    rotated = await db.execute(
        update(UserSession)
        .where(UserSession.id == session.id, UserSession.refresh_token_hash == token_hash)
        .values(
            refresh_token_hash=hash_opaque_token(new_refresh),
            previous_token_hash=token_hash,
            # last_seen_at is left alone: the web app refreshes on a timer, so only real API
            # calls (authenticate) may keep a session out of the idle limit.
            expires_at=now + REFRESH_TTL,
        )
    )
    if not rotated.rowcount:  # type: ignore[attr-defined]
        # Another request rotated it first: this token is now an old one.
        await db.rollback()
        await _detect_reuse(db, ctx, token_hash)
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "NO_SESSION"}])
    await db.commit()
    access, expires = svc.tokens.issue("access", user.id, session_id=session.id, role=user.role)
    return IssuedSession(user, session.id, access, expires, new_refresh)


async def _detect_reuse(db: AsyncSession, ctx: RequestInfo, token_hash: str) -> None:
    """An old refresh token came back: treat it as theft and end that session."""
    session = (
        await db.execute(select(UserSession).where(UserSession.previous_token_hash == token_hash))
    ).scalar_one_or_none()
    if session is None or session.revoked_at is not None:
        return
    session.revoked_at, session.revoke_reason = _now(), "refresh token reuse"
    user = await db.get(User, session.user_id)
    await _audit_and_commit(
        db,
        _event(
            ctx, "SESSION_REVOKED", user=user, session_id=session.id, reason="refresh token reuse"
        ),
    )


async def authenticate(db: AsyncSession, svc: AuthServices, access_token: str) -> AuthContext:
    """Check an access token against the database: session live, user active, role current."""
    try:
        claims = svc.tokens.verify(access_token, "access")
    except TokenError as exc:
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TOKEN_INVALID"}]) from exc
    row = (
        await db.execute(
            select(UserSession, User)
            .join(User, User.id == UserSession.user_id)
            .where(UserSession.id == claims.session_id, User.id == claims.user_id)
        )
    ).first()
    if row is None:
        raise AppError(401, NOT_AUTHENTICATED, [{"code": "TOKEN_INVALID"}])
    session, user = row
    now = _now()
    if (
        session.revoked_at is not None
        or not user.is_active
        or now - session.created_at > ABSOLUTE_SESSION
    ):
        raise AppError(401, SESSION_EXPIRED, [{"code": "SESSION_EXPIRED"}])
    if now - session.last_seen_at > LAST_SEEN_EVERY:
        session.last_seen_at = now  # API activity keeps the session out of the idle limit
        await db.commit()
    return AuthContext(user=user, session=session)


async def logout(db: AsyncSession, ctx: RequestInfo, auth: AuthContext) -> None:
    auth.session.revoked_at, auth.session.revoke_reason = _now(), "logout"
    await _audit_and_commit(db, _event(ctx, "LOGOUT", user=auth.user, session_id=auth.session.id))


def require_recent_mfa(auth: AuthContext) -> None:
    verified = auth.session.mfa_verified_at
    if verified is None or _now() - verified > RECENT_MFA:
        raise AppError(
            403,
            "Sign in again with your MFA code to do this.",
            [{"code": "MFA_REQUIRED"}],
        )


# --- Passwords, invitations and resets ---------------------------------------------------


async def _user_by_token(
    db: AsyncSession, kind: Literal["invite", "reset"], token: str
) -> User | None:
    token_hash = hash_opaque_token(token)
    column = User.invite_token_hash if kind == "invite" else User.reset_token_hash
    # FOR UPDATE: two submissions of one link run one after the other, and the second no longer
    # matches once the first has cleared the hash.
    return (
        await db.execute(select(User).where(column == token_hash).with_for_update())
    ).scalar_one_or_none()


async def accept_invite(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, token: str, password: str
) -> SignInResult:
    user = await _user_by_token(db, "invite", token)
    if user is None or user.password_hash is not None or not user.is_active:
        raise AppError(400, "This invitation link is not valid.", [{"code": "INVITE_INVALID"}])
    if user.invite_expires_at is None or user.invite_expires_at < _now():
        raise AppError(
            400,
            "This invitation has expired. Ask an Admin to resend it.",
            [{"code": "INVITE_EXPIRED"}],
        )
    _policy(password, user.email)
    user.password_hash = await hash_password(password)
    user.password_changed_at = _now()
    user.invite_token_hash = None
    user.invite_expires_at = None
    user.updated_at = _now()
    return await _sign_in(
        db, svc, ctx, user, via_link=True,
        first=_event(ctx, "PASSWORD_SET", user=user, reason="invitation accepted"),
    )  # fmt: skip


async def reset_password(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, token: str, password: str
) -> SignInResult | None:
    """Set a new password. An Admin without MFA (after an MFA reset) goes on to enrolment."""
    user = await _user_by_token(db, "reset", token)
    if user is None or not user.is_active or user.password_hash is None:
        raise AppError(400, "This reset link is not valid.", [{"code": "RESET_INVALID"}])
    if user.reset_expires_at is None or user.reset_expires_at < _now():
        raise AppError(
            400, "This reset link has expired. Ask an Admin for a new one.",
            [{"code": "RESET_EXPIRED"}],
        )  # fmt: skip
    _policy(password, user.email)
    now = _now()
    user.password_hash = await hash_password(password)
    user.password_changed_at = now
    user.reset_token_hash = None
    user.reset_expires_at = None
    user.failed_login_count = 0
    user.locked_until = None
    user.updated_at = now
    await _revoke_sessions(db, user.id, "password reset")
    password_set = _event(ctx, "PASSWORD_SET", user=user, reason="reset link")
    if user.role == Role.ADMIN and not user.mfa_enabled:
        return await _sign_in(db, svc, ctx, user, via_link=True, first=password_set)
    await _audit_and_commit(db, password_set)
    return None


async def change_password(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, current: str, new: str
) -> None:
    user = auth.user
    if _locked(user):
        raise AppError(423, LOCKED, [{"code": "ACCOUNT_LOCKED"}])
    if not await verify_password(current, user.password_hash):
        try:
            await _count_failure(db, ctx, user, "LOGIN_FAIL", "wrong current password")
        except AppError:
            # Locked by guessing from inside a session: end every session of the account.
            count = await _revoke_sessions(db, user.id, "locked by password guessing")
            await _audit_and_commit(
                db,
                _event(ctx, "SESSION_REVOKED", user=user, session_id=auth.session.id,
                       reason="locked by password guessing", after={"sessions_revoked": count}),
            )  # fmt: skip
            raise
        raise AppError(400, "The current password is not correct.", [{"code": "BAD_PASSWORD"}])
    _policy(new, user.email)
    user.password_hash = await hash_password(new)
    user.password_changed_at = _now()
    user.failed_login_count = 0
    user.updated_at = _now()
    await _revoke_sessions(db, user.id, "password changed", except_id=auth.session.id)
    await _audit_and_commit(
        db, _event(ctx, "PASSWORD_SET", user=user, session_id=auth.session.id, reason="changed")
    )


# --- MFA enrolment -----------------------------------------------------------------------


async def enrollment_user(
    db: AsyncSession, svc: AuthServices, auth: AuthContext | None, ticket: str | None
) -> tuple[User, AuthContext | None]:
    if auth is not None:
        # Lock the row and read it fresh, so a promotion committing meanwhile is seen.
        await db.refresh(auth.user, with_for_update=True)
        if _locked(auth.user):
            raise AppError(423, LOCKED, [{"code": "ACCOUNT_LOCKED"}])
        if auth.user.role == Role.ADMIN:
            # Admins set up MFA only from an emailed link (see _sign_in).
            raise AppError(
                403,
                "Admins set up MFA from an emailed link.",
                [{"code": "MFA_SETUP_LINK_REQUIRED"}],
            )
        return auth.user, auth
    if ticket:
        return await _user_from_ticket(db, svc, ticket, "enroll_ticket"), None
    raise AppError(401, NOT_AUTHENTICATED, [{"code": "NO_SESSION"}])


async def start_enrollment(db: AsyncSession, svc: AuthServices, user: User) -> Enrollment:
    if user.mfa_enabled:
        raise AppError(409, "MFA is already set up. Ask an Admin to reset it.")
    secret = new_secret()
    user.mfa_secret_encrypted = svc.cipher.encrypt(secret, f"mfa:{user.id}")
    user.mfa_last_used_step = None
    user.updated_at = _now()
    await db.commit()
    return Enrollment(secret=secret, otpauth_uri=provisioning_uri(secret, user.email))


async def confirm_enrollment(
    db: AsyncSession,
    svc: AuthServices,
    ctx: RequestInfo,
    user: User,
    auth: AuthContext | None,
    code: str,
) -> EnrollmentConfirmed:
    if user.mfa_enabled:
        raise AppError(409, "MFA is already set up. Ask an Admin to reset it.")
    if user.mfa_secret_encrypted is None or not is_totp_code(code.strip()):
        raise AppError(400, "Start MFA setup first, then enter the 6-digit code.")
    if not await _check_mfa_code(db, svc, user, code):
        await _count_failure(db, ctx, user, "MFA_FAIL", "wrong code at enrolment")
        raise AppError(401, "The code is not correct.", [{"code": "MFA_INVALID"}])
    await db.refresh(user)
    codes = new_recovery_codes()
    user.mfa_enabled = True
    user.mfa_recovery_hashes = [hash_recovery_code(c) for c in codes]
    user.updated_at = _now()
    issued = None
    if auth is None:
        issued = await _issue_session(db, svc, ctx, user, mfa=True)
        await write_audit(db, _event(ctx, "MFA_ENROLLED", user=user, session_id=issued.session_id))
        await _audit_and_commit(db, _event(ctx, "LOGIN", user=user, session_id=issued.session_id))
    else:
        auth.session.mfa_verified_at = _now()
        await _audit_and_commit(
            db, _event(ctx, "MFA_ENROLLED", user=user, session_id=auth.session.id)
        )
    return EnrollmentConfirmed(recovery_codes=codes, session=issued)


# --- Own sessions ------------------------------------------------------------------------


async def list_sessions(db: AsyncSession, auth: AuthContext) -> list[UserSession]:
    rows = await db.execute(
        select(UserSession)
        .where(
            UserSession.user_id == auth.user.id,
            UserSession.revoked_at.is_(None),
            UserSession.created_at > _now() - ABSOLUTE_SESSION,
        )
        .order_by(UserSession.last_seen_at.desc())
    )
    return list(rows.scalars())


async def revoke_own_session(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, session_id: uuid.UUID
) -> None:
    session = await db.get(UserSession, session_id)
    if session is None or session.user_id != auth.user.id or session.revoked_at is not None:
        raise AppError(404, "Session not found.")
    session.revoked_at, session.revoke_reason = _now(), "revoked by user"
    await _audit_and_commit(
        db, _event(ctx, "SESSION_REVOKED", user=auth.user, session_id=session.id)
    )


# --- Administration ----------------------------------------------------------------------


def user_summary(user: User) -> dict[str, Any]:
    return {
        "email": user.email,
        "full_name": user.full_name,
        "role": user.role,
        "is_active": user.is_active,
        "mfa_enabled": user.mfa_enabled,
    }


async def _send(svc: AuthServices, to: str, subject: str, body: str) -> None:
    # Called after the commit: the change stands even when the email fails.
    try:
        await svc.email.send(EmailMessage(to=to, subject=subject, text=body))
    except EmailSendError as exc:
        raise AppError(
            502,
            "The change was saved, but the email could not be sent. Send it again from "
            "Admin -> Users (Resend invitation or Send password reset link).",
        ) from exc


async def _send_invite(svc: AuthServices, user: User, token: str) -> None:
    link = f"{svc.web_origin}/invite/{token}"
    await _send(
        svc,
        user.email,
        "You are invited to IntelBook",
        f"Hello {user.full_name},\n\nYou have been invited to IntelBook as {user.role}.\n"
        f"Set your password here (the link works once and expires in 72 hours):\n\n{link}\n\n"
        "If you were not expecting this, ignore this email.\n\nCREST",
    )


def _new_invite(user: User) -> str:
    token = new_opaque_token()
    user.invite_token_hash = hash_opaque_token(token)
    user.invite_expires_at = _now() + INVITE_TTL
    user.invited_at = _now()
    return token


async def invite_user(
    db: AsyncSession,
    svc: AuthServices,
    ctx: RequestInfo,
    actor: User | None,
    email: str,
    full_name: str,
    role: Role,
) -> User:
    exists = (await db.execute(select(User.id).where(User.email == email))).first()
    if exists:
        raise AppError(409, "A user with this email already exists.", [{"code": "DUPLICATE"}])
    user = User(
        email=email,
        full_name=full_name,
        role=role.value,
        invited_by=actor.id if actor else None,
    )
    token = _new_invite(user)
    db.add(user)
    try:
        await db.flush()
    except IntegrityError as exc:  # a concurrent invite for the same email won
        await db.rollback()
        raise AppError(
            409, "A user with this email already exists.", [{"code": "DUPLICATE"}]
        ) from exc
    await _audit_and_commit(
        db,
        _event(ctx, "USER_INVITE", user=user, actor_id=actor.id if actor else None,
               after=user_summary(user), by_system=actor is None),
    )  # fmt: skip
    await _send_invite(svc, user, token)  # after commit: no email for a rolled-back invite
    return user


async def _load_user(db: AsyncSession, user_id: uuid.UUID) -> User:
    # Locked and read fresh: changes that clear MFA or count Admins must not act on a copy
    # that a concurrent MFA confirmation has already changed.
    user = await db.get(User, user_id, with_for_update=True, populate_existing=True)
    if user is None:
        raise AppError(404, "User not found.")
    return user


ADMIN_CHANGE_LOCK = 0x696261646D696E  # "ibadmin": serializes changes that can remove an Admin


async def _admin_lock(db: AsyncSession) -> None:
    """Held to commit by anything that may change who is a usable Admin. Always taken before
    any user row lock (and the audit lock comes last), so these paths cannot deadlock."""
    await db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": ADMIN_CHANGE_LOCK})


async def _active_admins(db: AsyncSession) -> int:
    await _admin_lock(db)  # re-entrant within a transaction
    return int(
        (
            await db.execute(
                select(func.count())
                .select_from(User)
                .where(
                    User.role == Role.ADMIN,
                    User.is_active,
                    User.password_hash.is_not(None),
                    User.mfa_enabled,
                )
            )
        ).scalar_one()
    )


async def update_user(
    db: AsyncSession,
    svc: AuthServices,
    ctx: RequestInfo,
    auth: AuthContext,
    user_id: uuid.UUID,
    *,
    full_name: str | None,
    role: Role | None,
    is_active: bool | None,
) -> User:
    await _admin_lock(db)
    user = await _load_user(db, user_id)
    before = user_summary(user)
    changing_role = role is not None and role.value != user.role
    deactivating = is_active is False and user.is_active
    reactivating = is_active is True and not user.is_active
    if user.id == auth.user.id and (changing_role or deactivating):
        raise AppError(409, "You cannot change your own role or deactivate yourself.")
    if changing_role:
        require_recent_mfa(auth)
    removes_admin = user.role == Role.ADMIN and (changing_role or deactivating)
    if removes_admin and user.mfa_enabled and await _active_admins(db) <= 1:
        raise AppError(409, "IntelBook needs at least one active Admin.")

    if full_name is not None:
        user.full_name = full_name
    events: list[str] = []
    if changing_role and role is not None:
        user.role = role.value
        # Sessions started under the old role end; the user signs in again (with MFA if the
        # new role is Admin).
        await _revoke_sessions(db, user.id, "role changed")
        if user.role == Role.ADMIN:
            # A factor enrolled while MFA was optional (possibly from a password-only session)
            # is not trusted for Admin: it is set up again from the emailed link.
            _clear_mfa(user)
        events.append("USER_ROLE_CHANGE")
    if deactivating:
        user.is_active = False
        await _revoke_sessions(db, user.id, "user deactivated")
        events.append("USER_DEACTIVATE")
    if reactivating:
        user.is_active = True
        user.failed_login_count = 0
        user.locked_until = None
        events.append("USER_REACTIVATE")
    if full_name is not None and full_name != before["full_name"] and not events:
        events.append("UPDATE")
    user.updated_at = _now()
    # A new Admin without MFA sets it up from an emailed link (see _sign_in).
    token = None
    if (
        (changing_role or reactivating)
        and user.role == Role.ADMIN
        and not user.mfa_enabled
        and user.is_active
        and user.password_hash is not None
    ):
        token = _set_reset_token(user)
    after = user_summary(user)
    for event_type in events:  # audit rows last
        await write_audit(
            db,
            _event(ctx, event_type, user=user, actor_id=auth.user.id,
                   session_id=auth.session.id, before=before, after=after),
        )  # fmt: skip
    if token:
        await write_audit(db, _reset_sent(ctx, auth, user))
    await db.commit()
    if token:
        await _send_reset(svc, user, token)
    return user


async def resend_invite(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, auth: AuthContext, user_id: uuid.UUID
) -> None:
    user = await _load_user(db, user_id)
    if user.password_hash is not None:
        raise AppError(409, "This user has already accepted the invitation.")
    if not user.is_active:
        raise AppError(409, "Reactivate the user before resending the invitation.")
    await reissue_invite(db, svc, ctx, auth, user)


async def reissue_invite(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, auth: AuthContext | None, user: User
) -> None:
    """A fresh invitation link for a user who has not accepted yet (the old link stops)."""
    token = _new_invite(user)
    await _audit_and_commit(
        db,
        _event(ctx, "USER_INVITE", user=user, actor_id=auth.user.id if auth else None,
               session_id=auth.session.id if auth else None, reason="resent",
               by_system=auth is None),
    )  # fmt: skip
    await _send_invite(svc, user, token)


async def send_reset_link(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, auth: AuthContext, user_id: uuid.UUID
) -> None:
    user = await _load_user(db, user_id)
    if user.password_hash is None or not user.is_active:
        raise AppError(409, "Only active users who have set a password can be sent a reset link.")
    token = await _new_reset(db, ctx, auth, user)
    await db.commit()
    await _send_reset(svc, user, token)


def _set_reset_token(user: User) -> str:
    token = new_opaque_token()
    user.reset_token_hash = hash_opaque_token(token)
    user.reset_expires_at = _now() + RESET_TTL
    return token


def _reset_sent(ctx: RequestInfo, auth: AuthContext | None, user: User) -> AuditEvent:
    return _event(
        ctx, "PASSWORD_RESET_SENT", user=user, actor_id=auth.user.id if auth else None,
        session_id=auth.session.id if auth else None, by_system=auth is None,
    )  # fmt: skip


async def _new_reset(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext | None, user: User
) -> str:
    """Set a reset token and audit it; for callers with no other change after it."""
    token = _set_reset_token(user)
    await write_audit(db, _reset_sent(ctx, auth, user))
    return token


async def send_first_admin_reset(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, user: User
) -> None:
    """create-admin: the first Admin accepted but never finished MFA; a reset link restarts
    password and MFA setup."""
    token = await _new_reset(db, ctx, None, user)
    await db.commit()
    await _send_reset(svc, user, token)


async def _send_reset(svc: AuthServices, user: User, token: str) -> None:
    link = f"{svc.web_origin}/reset/{token}"
    extra = (
        "Your MFA has been reset: after setting the password you will set up MFA again.\n\n"
        if user.role == Role.ADMIN and not user.mfa_enabled
        else ""
    )
    await _send(
        svc,
        user.email,
        "Reset your IntelBook password",
        f"Hello {user.full_name},\n\nAn Admin has sent you a password reset link. "
        f"It works once and expires in 1 hour:\n\n{link}\n\n{extra}"
        "If you did not ask for this, tell your Admin.\n\nCREST",
    )


async def reset_mfa(
    db: AsyncSession, svc: AuthServices, ctx: RequestInfo, auth: AuthContext, user_id: uuid.UUID
) -> None:
    """Clear a user's MFA. An Admin is also sent a reset link: Admins re-enrol only from an
    emailed link, so a stolen password alone cannot set up a new authenticator."""
    await _admin_lock(db)
    user = await _load_user(db, user_id)
    if user.id == auth.user.id:
        raise AppError(409, "Ask another Admin to reset your MFA.")
    if user.role == Role.ADMIN and user.mfa_enabled and await _active_admins(db) <= 1:
        raise AppError(409, "IntelBook needs at least one active Admin.")
    _clear_mfa(user)
    user.updated_at = _now()
    await _revoke_sessions(db, user.id, "MFA reset")
    token = None
    if user.role == Role.ADMIN and user.is_active and user.password_hash is not None:
        token = _set_reset_token(user)
    await write_audit(
        db,
        _event(ctx, "MFA_RESET", user=user, actor_id=auth.user.id, session_id=auth.session.id),
    )
    if token:
        await write_audit(db, _reset_sent(ctx, auth, user))
    await db.commit()
    if token:
        await _send_reset(svc, user, token)


def _clear_mfa(user: User) -> None:
    user.mfa_enabled = False
    user.mfa_secret_encrypted = None
    user.mfa_recovery_hashes = None
    user.mfa_last_used_step = None


async def revoke_user_sessions(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, user_id: uuid.UUID
) -> int:
    user = await _load_user(db, user_id)
    count = await _revoke_sessions(db, user.id, "revoked by admin")
    await _audit_and_commit(
        db,
        _event(ctx, "SESSION_REVOKED", user=user, actor_id=auth.user.id,
               session_id=auth.session.id, after={"sessions_revoked": count}),
    )  # fmt: skip
    return count


DELETE_REFUSED = {
    "not_found": (404, "User not found."),
    "self": (409, "You cannot delete yourself."),
    "accepted": (409, "This person has accepted their invitation. Deactivate them instead."),
    "last_admin": (409, "IntelBook needs at least one active Admin."),
    "in_use": (409, "This user has records in IntelBook. Deactivate them instead."),
    "not_admin": (403, "Only an active Admin can delete users."),
}


async def delete_user(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    user_id: uuid.UUID,
    *,
    confirm_email: str,
    production: bool,
) -> None:
    """Permanently delete a user (PLAN.md §5.1): anyone who never accepted the invitation, and
    outside production (dummy data) anyone else, never yourself or the last usable Admin.
    The database function ib_delete_user applies the same rules again; ib_app has no DELETE."""
    await _admin_lock(db)
    user = await _load_user(db, user_id)
    refusal = None
    if user.id == auth.user.id:
        refusal = "self"
    elif production and user.password_hash is not None:
        refusal = "accepted"
    if refusal:
        raise AppError(*DELETE_REFUSED[refusal])
    if confirm_email.strip().casefold() != user.email.casefold():
        raise AppError(400, "Type the user's email exactly to confirm.")
    if user.role == Role.ADMIN:
        require_recent_mfa(auth)  # removing an Admin, like a role change
    before = user_summary(user)
    db.expunge(user)  # the row is about to go; the session must not write it back
    outcome = (
        await db.execute(
            text("SELECT public.ib_delete_user(:user_id, :actor_id)"),
            {"user_id": user_id, "actor_id": auth.user.id},
        )
    ).scalar_one()
    if outcome != "deleted":
        await db.rollback()
        raise AppError(*DELETE_REFUSED.get(outcome, (409, "This user cannot be deleted.")))
    await write_audit(
        db,
        AuditEvent(
            event_type="USER_DELETE", entity_type="user", entity_id=user_id,
            user_id=auth.user.id, before_state=before, ip_address=ctx.ip_address,
            user_agent=ctx.user_agent, request_id=ctx.request_id, session_id=auth.session.id,
        ),
    )  # fmt: skip
    await db.commit()


async def list_users(db: AsyncSession) -> list[User]:
    return list((await db.execute(select(User).order_by(User.full_name, User.email))).scalars())


async def bootstrap_admin(
    db: AsyncSession, svc: AuthServices, email: str, full_name: str
) -> Literal["exists", "taken", "inactive", "invited", "reset_sent"]:
    """The create-admin command. Refused once an Admin who can sign in (MFA set up) exists;
    until then it can always recover: a new or re-sent invitation, or, for a first Admin who
    set a password but never finished MFA, a reset link."""
    ctx = RequestInfo()
    if await _active_admins(db):
        return "exists"
    user = (
        await db.execute(
            select(User)
            .where(User.email == email)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if user is None:
        await invite_user(db, svc, ctx, None, email, full_name, Role.ADMIN)
        return "invited"
    if user.role != Role.ADMIN:
        return "taken"
    if not user.is_active:
        return "inactive"
    if user.password_hash is None:
        await reissue_invite(db, svc, ctx, None, user)
        return "invited"
    _clear_mfa(user)  # anything half set up is discarded
    user.failed_login_count = 0
    user.locked_until = None
    await _revoke_sessions(db, user.id, "first admin restart")
    await send_first_admin_reset(db, svc, ctx, user)
    return "reset_sent"
