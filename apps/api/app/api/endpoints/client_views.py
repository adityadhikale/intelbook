"""Client views (PLAN.md §17): CREST's view on an instrument for one client. All roles read;
Analyst and Admin write, with a reason for a replacement or a removal."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request

from app.api.advisory_schemas import ClientViewCreate, ClientViewOut, ClientViewUpdate, ReasonBody
from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, Envelope
from app.core.envelope import ok
from app.core.errors import AppError
from app.services import client_views as service

router = APIRouter(tags=["client-views"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Writer = Annotated[AuthContext, require_role(Role.ANALYST)]


@router.get(
    "/clients/{client_id}/client-views", response_model=Envelope[list[ClientViewOut]], **OUT
)
async def list_client_views(
    client_id: uuid.UUID, auth: Reader, db: DbSession,
    include_history: Annotated[bool, Query(alias="includeHistory")] = False,
) -> Any:  # fmt: skip
    return ok(await service.list_views(db, client_id, include_history=include_history))


@router.post(
    "/clients/{client_id}/client-views", response_model=Envelope[ClientViewOut], status_code=201,
    **OUT,
)  # fmt: skip
async def create_client_view(
    client_id: uuid.UUID, body: ClientViewCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await service.create_view(
        db, request_info(request), auth, client_id, instrument_id=body.instrument_id,
        view=body.view, rationale=body.rationale, effective_from=body.effective_from,
    )  # fmt: skip
    return ok(data, "View added.")


@router.put(
    "/clients/{client_id}/client-views/{view_id}", response_model=Envelope[ClientViewOut], **OUT
)
async def replace_client_view(
    client_id: uuid.UUID, view_id: uuid.UUID, body: ClientViewUpdate, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    changes = {k: getattr(body, k) for k in body.model_fields_set - {"reason"}}
    if "view" in changes and changes["view"] is None:
        raise AppError(400, "The view cannot be cleared. Remove it instead.")
    if "effective_from" in changes and changes["effective_from"] is None:
        changes.pop("effective_from")
    data = await service.supersede_view(
        db, request_info(request), auth, client_id, view_id, changes, body.reason
    )
    return ok(data, "View saved.")


@router.delete("/clients/{client_id}/client-views/{view_id}", response_model=Envelope[None], **OUT)
async def remove_client_view(
    client_id: uuid.UUID, view_id: uuid.UUID, body: ReasonBody, request: Request,
    auth: Writer, db: DbSession,
) -> Any:  # fmt: skip
    await service.archive_view(db, request_info(request), auth, client_id, view_id, body.reason)
    return ok(None, "View removed.")
