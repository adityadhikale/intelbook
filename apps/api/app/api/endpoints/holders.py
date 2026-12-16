"""Holders (PLAN.md M2, §15 screen 7, §17.2, §22.4).

Read: every role. Create and update: Analyst and Admin. Soft delete and the PAN reveal:
Admin, on a session that passed MFA. Responses carry the PAN masked; warnings that do not
stop a save (PAN type, the same PAN under another client) come back in meta.warnings.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Header, Request
from pydantic import Field

from app.api.deps import (
    AuthContext,
    DbSession,
    Role,
    get_pan_guard,
    request_info,
    require_role,
)
from app.api.schemas import OUT, ApiModel, Envelope, HolderOut, PanOut
from app.core.envelope import ok
from app.core.ratelimit import RateLimiter
from app.core.security.pan import PanGuard
from app.services import holders as service
from app.services.clients import parse_if_match

router = APIRouter(tags=["holders"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
Pans = Annotated[PanGuard, Depends(get_pan_guard)]
IfMatch = Annotated[str | None, Header(description="The holder's dataVersion")]

HolderType = Literal["individual", "huf", "company", "trust", "llp", "partnership"]
TaxStatus = Literal["resident", "nri", "huf", "company", "trust", "other"]
Name = Annotated[str, Field(min_length=1, max_length=200)]
Short = Annotated[str, Field(max_length=100)]
Pan = Annotated[str, Field(max_length=20)]
Notes = Annotated[str, Field(max_length=2000)]
Reason = Annotated[str, Field(min_length=3, max_length=1000)]


class HolderCreateBody(ApiModel):
    holder_code: Annotated[str, Field(min_length=1, max_length=20)]
    name: Name
    holder_type: HolderType
    relation: Short | None = None
    pan: Pan | None = None
    date_of_birth: date | None = None
    tax_status: TaxStatus | None = None
    kyc_status: Short | None = None
    notes: Notes | None = None


class HolderUpdateBody(ApiModel):
    """Only the fields sent change; send null to clear an optional field (pan: null removes
    the PAN). The Holder Code does not change here."""

    name: Name | None = None
    holder_type: HolderType | None = None
    relation: Short | None = None
    pan: Pan | None = None
    date_of_birth: date | None = None
    tax_status: TaxStatus | None = None
    kyc_status: Short | None = None
    notes: Notes | None = None


class HolderDeleteBody(ApiModel):
    reason: Reason


def _blank_to_none(value: str | None) -> str | None:
    if value is None:
        return None
    return value.strip() or None


TEXT_FIELDS = ("relation", "pan", "kyc_status", "notes")


def _limit_pan_saves(request: Request, auth: AuthContext) -> None:
    """Saves that carry a PAN are rate-limited per user: each answers whether that PAN is
    already on record, so they must not become a way to guess a PAN (§22.4)."""
    limiter: RateLimiter = request.app.state.rate_limits["pan"]
    limiter.check(f"user:{auth.user.id}")


def _meta(warnings: list[dict[str, str]]) -> dict[str, Any] | None:
    return {"warnings": warnings} if warnings else None


@router.get("/clients/{client_id}/holders", response_model=Envelope[list[HolderOut]], **OUT)
async def list_holders(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    rows = await service.list_holders(db, client_id)
    return ok([service.holder_view(row) for row in rows])


@router.post(
    "/clients/{client_id}/holders",
    status_code=201,
    response_model=Envelope[HolderOut],
    **OUT,
)
async def create_holder(
    client_id: uuid.UUID,
    body: HolderCreateBody,
    auth: Writer,
    pans: Pans,
    request: Request,
    db: DbSession,
) -> Any:
    if body.pan and body.pan.strip():
        _limit_pan_saves(request, auth)
    saved = await service.create_holder(
        db, request_info(request), auth, pans, client_id,
        holder_code=body.holder_code,
        name=body.name.strip(),
        holder_type=body.holder_type,
        relation=_blank_to_none(body.relation),
        pan=_blank_to_none(body.pan),
        date_of_birth=body.date_of_birth,
        tax_status=body.tax_status,
        kyc_status=_blank_to_none(body.kyc_status),
        notes=_blank_to_none(body.notes),
    )  # fmt: skip
    return ok(
        service.holder_view(saved.row),
        f"Holder {saved.row.holder.holder_code} added.",
        _meta(saved.warnings),
    )


@router.get("/holders/{holder_id}", response_model=Envelope[HolderOut], **OUT)
async def get_holder(holder_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(service.holder_view(await service.get_holder(db, holder_id)))


@router.put("/holders/{holder_id}", response_model=Envelope[HolderOut], **OUT)
async def update_holder(
    holder_id: uuid.UUID,
    body: HolderUpdateBody,
    auth: Writer,
    pans: Pans,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    changes: dict[str, Any] = {name: getattr(body, name) for name in body.model_fields_set}
    if isinstance(changes.get("name"), str):
        changes["name"] = changes["name"].strip() or None  # blank is refused as required
    for name in TEXT_FIELDS:
        if name in changes:
            changes[name] = _blank_to_none(changes[name])
    if changes.get("pan"):
        _limit_pan_saves(request, auth)
    saved = await service.update_holder(
        db, request_info(request), auth, pans, holder_id, changes,
        expected_version=parse_if_match(if_match, "holder"),
    )  # fmt: skip
    return ok(service.holder_view(saved.row), "Holder updated.", _meta(saved.warnings))


@router.delete("/holders/{holder_id}", response_model=Envelope[None], **OUT)
async def delete_holder(
    holder_id: uuid.UUID,
    body: HolderDeleteBody,
    auth: Admin,
    request: Request,
    db: DbSession,
    if_match: IfMatch = None,
) -> Any:
    await service.delete_holder(
        db, request_info(request), auth, holder_id,
        reason=body.reason.strip(), expected_version=parse_if_match(if_match, "holder"),
    )  # fmt: skip
    return ok(None, "Holder deleted.")


@router.post("/holders/{holder_id}/pan/reveal", response_model=Envelope[PanOut], **OUT)
async def reveal_pan(
    holder_id: uuid.UUID, auth: Admin, pans: Pans, request: Request, db: DbSession
) -> Any:
    pan = await service.reveal_pan(db, request_info(request), auth, pans, holder_id)
    return ok({"pan": pan}, "PAN shown. This has been recorded in the audit log.")
