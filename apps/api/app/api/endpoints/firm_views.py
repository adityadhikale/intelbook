"""Firm views (PLAN.md §17): CREST's view on an instrument, for every client. All roles read;
Analyst and Admin write, with a reason for a replacement or a removal."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.advisory_schemas import (
    EffectiveViewOut,
    FirmViewCreate,
    FirmViewOut,
    FirmViewUpdate,
    ReasonBody,
)
from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, Envelope
from app.core.envelope import ok
from app.core.errors import AppError
from app.services import firm_views as service

router = APIRouter(tags=["firm-views"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]


@router.get("/views/firm", response_model=Envelope[list[FirmViewOut]], **OUT)
async def list_firm_views(
    auth: Reader, db: DbSession,
    include_history: Annotated[bool, Query(alias="includeHistory")] = False,
    instrument_id: Annotated[uuid.UUID | None, Query(alias="instrumentId")] = None,
) -> Any:  # fmt: skip
    return ok(
        await service.list_views(db, include_history=include_history, instrument_id=instrument_id)
    )


@router.post("/views/firm", response_model=Envelope[FirmViewOut], status_code=201, **OUT)
async def create_firm_view(
    body: FirmViewCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    values = {name: getattr(body, name) for name in service.FIELDS}
    data = await service.create_view(db, request_info(request), auth, body.instrument_id, values)
    return ok(data, "View added.")


@router.put("/views/firm/{view_id}", response_model=Envelope[FirmViewOut], **OUT)
async def replace_firm_view(
    view_id: uuid.UUID, body: FirmViewUpdate, request: Request, auth: Writer, db: DbSession
) -> Any:
    changes = {k: getattr(body, k) for k in body.model_fields_set - {"reason"}}
    if "view" in changes and changes["view"] is None:
        raise AppError(400, "The view cannot be cleared. Remove it instead.")
    data = await service.supersede_view(
        db, request_info(request), auth, view_id, changes, body.reason
    )
    return ok(data, "View saved.")


@router.delete("/views/firm/{view_id}", response_model=Envelope[None], **OUT)
async def remove_firm_view(
    view_id: uuid.UUID, body: ReasonBody, request: Request, auth: Writer, db: DbSession
) -> Any:
    await service.archive_view(db, request_info(request), auth, view_id, body.reason)
    return ok(None, "View removed.")


@router.get("/clients/{client_id}/views", response_model=Envelope[list[EffectiveViewOut]], **OUT)
async def list_effective_views(client_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await service.effective_views(db, client_id))
