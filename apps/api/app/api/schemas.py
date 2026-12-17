"""Request and response models (PLAN.md §17.1, §22.8).

Requests: camelCase JSON, unknown fields refused. Responses: the standard envelope around a
typed `data`, so the OpenAPI schema (and the web app's generated client) knows every field.
Routes declare `response_model=Envelope[...]` with `response_model_exclude_unset=True`, so a
field the endpoint does not set is left out rather than sent as null.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel

from app.core.roles import Role


class ApiModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        alias_generator=to_camel,
        populate_by_name=True,
        str_strip_whitespace=False,
    )


class OutModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True)


class Envelope[T](OutModel):
    is_success: bool
    message: str
    data: T
    meta: dict[str, Any] | None = None


# Shared route options: leave out fields the endpoint did not set.
OUT: dict[str, Any] = {"response_model_exclude_unset": True}


class Status(OutModel):
    status: str


class UserOut(OutModel):
    id: str
    email: str
    full_name: str
    role: Role
    mfa_enabled: bool


class MeOut(UserOut):
    session_id: str
    permissions: list[str]


class SessionOut(OutModel):
    """A new signed-in session: the access token (the refresh token is in the cookie)."""

    access_token: str
    token_type: str
    expires_at: datetime
    user: UserOut


class SignInOut(OutModel):
    """What the password step leads to: a session, an MFA code step or MFA enrolment.

    Exactly one of: `accessToken` (+ tokenType, expiresAt, user); `mfaRequired` + `mfaTicket`
    (+ expiresAt); `mfaEnrollmentRequired` + `enrollmentTicket` (+ expiresAt).
    """

    access_token: str | None = None
    token_type: str | None = None
    expires_at: datetime | None = None
    user: UserOut | None = None
    mfa_required: bool | None = None
    mfa_ticket: str | None = None
    mfa_enrollment_required: bool | None = None
    enrollment_ticket: str | None = None


class EnrollmentOut(OutModel):
    secret: str
    otpauth_uri: str


class EnrollmentConfirmedOut(OutModel):
    """Recovery codes; with an enrolment ticket also a new session (as in SignInOut)."""

    recovery_codes: list[str]
    access_token: str | None = None
    token_type: str | None = None
    expires_at: datetime | None = None
    user: UserOut | None = None


class OwnSessionOut(OutModel):
    id: str
    created_at: datetime
    last_seen_at: datetime
    ip_address: str | None
    user_agent: str | None
    current: bool


class AdminUserOut(OutModel):
    id: str
    email: str
    full_name: str
    role: Role
    is_active: bool
    mfa_enabled: bool
    invite_pending: bool
    invited_at: datetime | None
    last_login_at: datetime | None
    locked: bool
    created_at: datetime | None
    # Can be permanently deleted here: never accepted the invitation, or not production.
    deletable: bool


class RevokedOut(OutModel):
    sessions_revoked: int


class PersonOut(OutModel):
    id: str
    full_name: str


class BusinessLineOut(OutModel):
    business_line: str
    category: str | None


class ClientOut(OutModel):
    id: str
    client_code: str
    name: str
    client_type: str
    status: str
    onboarding_date: date | None
    relationship_manager: PersonOut | None
    risk_profile: str | None
    notes: str | None
    business_lines: list[BusinessLineOut]
    # Send back as If-Match on the next change (PLAN.md §17.1).
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class HolderOut(OutModel):
    id: str
    client_id: str
    client_code: str
    holder_code: str
    name: str
    holder_type: str
    relation: str | None
    # "XXXXXX234F": the full PAN only comes from the Admin reveal (PLAN.md §22.4).
    pan_masked: str | None
    date_of_birth: date | None
    tax_status: str | None
    kyc_status: str | None
    notes: str | None
    data_version: int
    created_at: datetime
    updated_at: datetime | None


class PanOut(OutModel):
    pan: str


class AccountOut(OutModel):
    id: str
    client_id: str
    client_code: str
    holder_id: str
    holder_code: str
    holder_name: str
    account_code: str
    label: str | None
    account_type: str
    provider: str
    # The full value for Analyst and Admin; a Viewer sees "XXXX" and the last four (§9.3).
    external_ref: str | None
    depository: str | None
    dp_id: str | None
    currency: str
    is_advised: bool
    sleeve: str | None
    status: str
    opened_on: date | None
    closed_on: date | None
    notes: str | None
    data_version: int
    created_at: datetime
    updated_at: datetime | None
