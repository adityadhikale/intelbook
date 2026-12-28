"""Admin → Market data (PLAN.md M11, M12, §17.2). Analysts may look; only an Admin loads again."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request

from app.api.deps import AuthContext, DbSession, Role, require_role
from app.api.schemas import OUT, ApiModel, Envelope, MarketDataStatusOut
from app.core.envelope import ok
from app.services.marketdata import service

router = APIRouter(prefix="/admin/market-data", tags=["admin-market-data"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
Analyst = Annotated[AuthContext, require_role(Role.ANALYST)]


class MarketDataRunIn(ApiModel):
    source: Literal["nse", "bse", "amfi"]
    date: date


@router.get("/runs", response_model=Envelope[MarketDataStatusOut], **OUT)
async def list_runs(auth: Analyst, request: Request, db: DbSession) -> Any:
    return ok(await service.status(db, request.app.state.settings.market_downloads))


@router.post("/runs", response_model=Envelope[None], status_code=202, **OUT)
async def run_again(body: MarketDataRunIn, auth: Admin, request: Request, db: DbSession) -> Any:
    await service.request_run(
        db, auth, body.source, body.date,
        request.app.state.settings.market_downloads,
    )  # fmt: skip
    return ok(None, "The load has been queued. It shows here in a minute or two.")
