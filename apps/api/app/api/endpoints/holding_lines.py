"""Edit, add and remove one holding line (PLAN.md §17, Journey 6). Analyst and Admin, with a
reason. Each call writes a new version of the account's snapshot; see services/holding_edit."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Request
from pydantic import Field, StringConstraints

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, ApiModel, Envelope, HoldingEditOut
from app.core.envelope import ok
from app.core.errors import AppError
from app.services import holding_edit as service

router = APIRouter(tags=["holding-lines"])

Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]
Money = Annotated[Decimal, Field(max_digits=30, decimal_places=8)]


class HoldingLineUpdate(ApiModel):
    """Only the fields sent change. The rupee amounts and the profit are worked out again."""

    quantity: Money | None = None
    avg_cost: Money | None = None
    invested: Money | None = None
    market_value: Money | None = None
    fx_rate: Money | None = None
    is_advised: bool | None = None
    reason: Reason


class HoldingLineCreate(ApiModel):
    instrument_id: uuid.UUID
    quantity: Money
    avg_cost: Money | None = None
    invested: Money | None = None
    market_value: Money
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] = "INR"
    fx_rate: Money | None = None
    is_advised: bool | None = None
    as_of_date: date | None = None
    reason: Reason


class HoldingLineDelete(ApiModel):
    reason: Reason


@router.patch("/holding-lines/{line_id}", response_model=Envelope[HoldingEditOut], **OUT)
async def update_holding_line(
    line_id: uuid.UUID, body: HoldingLineUpdate, request: Request, auth: Writer, db: DbSession
) -> Any:
    sent = body.model_fields_set - {"reason"}
    changes = {k: getattr(body, k) for k in sent}
    if ("quantity" in sent and body.quantity is None) or (
        "market_value" in sent and (body.market_value is None)
    ):
        raise AppError(400, "The quantity and the market value cannot be cleared.")
    if not changes:
        raise AppError(400, "Send at least one field to change.")
    if "is_advised" in sent and body.is_advised is None:
        raise AppError(400, "Advised must be true or false.")
    data = await service.edit_line(db, request_info(request), auth, line_id, changes, body.reason)
    return ok(data, "Holding line updated.")


@router.post(
    "/accounts/{account_id}/holding-lines",
    response_model=Envelope[HoldingEditOut], status_code=201, **OUT,
)  # fmt: skip
async def add_holding_line(
    account_id: uuid.UUID, body: HoldingLineCreate, request: Request, auth: Writer, db: DbSession
) -> Any:
    values = body.model_dump(exclude={"reason"})
    data = await service.add_line(db, request_info(request), auth, account_id, values, body.reason)
    return ok(data, "Holding line added.")


@router.delete("/holding-lines/{line_id}", response_model=Envelope[HoldingEditOut], **OUT)
async def remove_holding_line(
    line_id: uuid.UUID, body: HoldingLineDelete, request: Request, auth: Writer, db: DbSession
) -> Any:
    data = await service.remove_line(db, request_info(request), auth, line_id, body.reason)
    return ok(data, "Holding line removed.")
