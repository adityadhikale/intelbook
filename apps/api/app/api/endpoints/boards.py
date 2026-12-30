"""The advisory boards, the status history of a record and plan against actual (PLAN.md §15
screens 9 and 16). Read: every role; the reason of a change shows to Analysts and Admins."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.advisory_schemas import (
    FirmActionOut,
    FirmRequestOut,
    PlanActualOut,
    StatusEventOut,
)
from app.api.deps import AuthContext, DbSession, Role, require_role
from app.api.schemas import OUT, Envelope
from app.core.envelope import ok
from app.services import boards as service
from app.services import plan_actual

router = APIRouter(tags=["boards"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
OnDate = Annotated[date | None, Query(alias="date", description="As-of date; default today")]
History = Envelope[list[StatusEventOut]]


@router.get("/firm/action-items", response_model=Envelope[list[FirmActionOut]], **OUT)
async def firm_action_items(auth: Reader, db: DbSession) -> Any:
    return ok(await service.firm_actions(db))


@router.get("/firm/data-requests", response_model=Envelope[list[FirmRequestOut]], **OUT)
async def firm_data_requests(auth: Reader, db: DbSession) -> Any:
    return ok(await service.firm_requests(db))


@router.get("/clients/{client_id}/review-notes/{item_id}/history", response_model=History, **OUT)
async def review_note_history(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    role = Role(auth.user.role)
    return ok(await service.status_history(db, client_id, "review_note", item_id, role))


@router.get("/clients/{client_id}/action-items/{item_id}/history", response_model=History, **OUT)
async def action_item_history(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    role = Role(auth.user.role)
    return ok(await service.status_history(db, client_id, "action_item", item_id, role))


@router.get("/clients/{client_id}/data-requests/{item_id}/history", response_model=History, **OUT)
async def data_request_history(
    client_id: uuid.UUID, item_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    role = Role(auth.user.role)
    return ok(await service.status_history(db, client_id, "data_request", item_id, role))


@router.get(
    "/clients/{client_id}/allocation-plans/{plan_id}/history", response_model=History, **OUT
)
async def allocation_plan_history(
    client_id: uuid.UUID, plan_id: uuid.UUID, auth: Reader, db: DbSession
) -> Any:
    return ok(await service.plan_history(db, client_id, plan_id, Role(auth.user.role)))


@router.get(
    "/clients/{client_id}/plans-vs-actual", response_model=Envelope[list[PlanActualOut]], **OUT
)
async def active_plans_vs_actual(
    client_id: uuid.UUID, auth: Reader, db: DbSession, as_of: OnDate = None
) -> Any:
    return ok(await plan_actual.active_plans(db, client_id, as_of))


@router.get(
    "/clients/{client_id}/allocation-plans/{plan_id}/vs-actual",
    response_model=Envelope[PlanActualOut],
    **OUT,
)
async def plan_vs_actual(
    client_id: uuid.UUID, plan_id: uuid.UUID, auth: Reader, db: DbSession, as_of: OnDate = None
) -> Any:
    return ok(await plan_actual.vs_actual(db, client_id, plan_id, as_of))
