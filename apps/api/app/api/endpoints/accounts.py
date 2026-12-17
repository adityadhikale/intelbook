"""Accounts (PLAN.md M2, §15 screen 6, §17.2).

Read: every role (a Viewer sees the External Ref and DP ID masked). Create and update:
Analyst and Admin. Soft delete: Admin, on a session that passed MFA. The Account Code does
not change here.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, Request
from pydantic import Field

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, AccountOut, ApiModel, Envelope
from app.core.envelope import ok
from app.services import accounts as service
from app.services.clients import parse_if_match

router = APIRouter(tags=["accounts"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
IfMatch = Annotated[str | None, Header(description="The account's dataVersion")]

AccountType = Literal[
    "demat", "pms", "mf_platform", "mf_folio", "etf_demat", "offshore_fund", "us_broker",
    "aif", "bank", "nps", "bond", "fd", "other",
]  # fmt: skip
Status = Literal["active", "closed"]
Depository = Literal["NSDL", "CDSL"]
Short = Annotated[str, Field(max_length=200)]
Currency = Annotated[str, Field(min_length=3, max_length=3)]
Notes = Annotated[str, Field(max_length=2000)]
Reason = Annotated[str, Field(min_length=3, max_length=1000)]


class AccountCreateBody(ApiModel):
    account_code: Annotated[str, Field(min_length=1, max_length=30)]
    holder_id: uuid.UUID
    product_id: uuid.UUID | None = None
    label: Short | None = None
    account_type: AccountType
    provider: Annotated[str, Field(min_length=1, max_length=200)]
    external_ref: Short | None = None
    depository: Depository | None = None
    dp_id: Short | None = None
    currency: Currency = "INR"
    is_advised: bool
    sleeve: Short | None = None
    status: Status = "active"
    opened_on: date | None = None
    closed_on: date | None = None
    notes: Notes | None = None


class AccountUpdateBody(ApiModel):
    """Only the fields sent change; send null to clear an optional field. The Account Code
    does not change here."""

    holder_id: uuid.UUID | None = None
    product_id: uuid.UUID | None = None
    label: Short | None = None
    account_type: AccountType | None = None
    provider: Annotated[str, Field(min_length=1, max_length=200)] | None = None
    external_ref: Short | None = None
    depository: Depository | None = None
    dp_id: Short | None = None
    currency: Currency | None = None
    is_advised: bool | None = None
    sleeve: Short | None = None
    status: Status | None = None
    opened_on: date | None = None
    closed_on: date | None = None
    notes: Notes | None = None


class AccountDeleteBody(ApiModel):
    reason: Reason


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


TEXT_FIELDS = ("label", "external_ref", "dp_id", "sleeve", "notes")


def _view(row: service.AccountRow, auth: AuthContext) -> dict[str, Any]:
    return service.account_view(row, full_ref=auth.role != Role.VIEWER)


@router.get("/clients/{client_id}/accounts", response_model=Envelope[list[AccountOut]], **OUT)
async def list_accounts(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await service.list_accounts(db, client_id)
    return ok([_view(row, auth) for row in rows])


@router.post(
    "/clients/{client_id}/accounts",
    status_code=201,
    response_model=Envelope[AccountOut],
    **OUT,
)
async def create_account(
    client_id: uuid.UUID, body: AccountCreateBody, auth: Writer, request: Request, db: DbSession
) -> Any:
    row = await service.create_account(
        db, request_info(request), auth, client_id,
        account_code=body.account_code,
        holder_id=body.holder_id,
        product_id=body.product_id,
        label=_blank_to_none(body.label),
        account_type=body.account_type,
        provider=body.provider.strip(),
        external_ref=_blank_to_none(body.external_ref),
        depository=body.depository,
        dp_id=_blank_to_none(body.dp_id),
        currency=body.currency,
        is_advised=body.is_advised,
        sleeve=_blank_to_none(body.sleeve),
        status=body.status,
        opened_on=body.opened_on,
        closed_on=body.closed_on,
        notes=_blank_to_none(body.notes),
    )  # fmt: skip
    return ok(_view(row, auth), f"Account {row.account.account_code} added.")


@router.get("/accounts/{account_id}", response_model=Envelope[AccountOut], **OUT)
async def get_account(account_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(_view(await service.get_account(db, account_id), auth))


@router.put("/accounts/{account_id}", response_model=Envelope[AccountOut], **OUT)
async def update_account(
    account_id: uuid.UUID,
    body: AccountUpdateBody,
    auth: Writer,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if isinstance(changes.get("provider"), str):
        changes["provider"] = changes["provider"].strip() or None  # blank is refused as required
    for name in TEXT_FIELDS:
        if name in changes:
            changes[name] = _blank_to_none(changes[name])
    row = await service.update_account(
        db, request_info(request), auth, account_id, changes,
        expected_version=parse_if_match(if_match, "account"),
    )  # fmt: skip
    return ok(_view(row, auth), "Account updated.")


@router.delete("/accounts/{account_id}", response_model=Envelope[None], **OUT)
async def delete_account(
    account_id: uuid.UUID,
    body: AccountDeleteBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    await service.delete_account(
        db, request_info(request), auth, account_id,
        reason=body.reason.strip(), expected_version=parse_if_match(if_match, "account"),
    )  # fmt: skip
    return ok(None, "Account deleted.")
