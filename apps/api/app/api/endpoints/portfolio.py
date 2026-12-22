"""Valuation and consolidated holdings of a client (PLAN.md §17, Analytics). Read: every role."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import AuthContext, DbSession, Role, require_role
from app.api.schemas import OUT, ConsolidatedOut, Envelope, ValuationOut
from app.core.envelope import ok
from app.services import portfolio as service

router = APIRouter(tags=["portfolio"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
OnDate = Annotated[date | None, Query(alias="date", description="As-of date; default today")]


@router.get("/clients/{client_id}/valuation", response_model=Envelope[ValuationOut], **OUT)
async def client_valuation(
    client_id: uuid.UUID, auth: Reader, db: DbSession, as_of: OnDate = None
) -> Any:
    return ok(await service.valuation(db, client_id, as_of))


@router.get("/clients/{client_id}/consolidated", response_model=Envelope[ConsolidatedOut], **OUT)
async def client_consolidated(
    client_id: uuid.UUID, auth: Reader, db: DbSession, as_of: OnDate = None
) -> Any:
    return ok(await service.consolidated(db, client_id, as_of))
