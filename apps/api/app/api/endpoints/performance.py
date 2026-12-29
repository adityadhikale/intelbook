"""Returns (PLAN.md §12, §17.2), the firm dashboard and the list of benchmarks. Read: every role."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from app.api.deps import AuthContext, DbSession, Role, require_role
from app.api.schemas import (
    OUT,
    BenchmarkOut,
    ClientPerformanceOut,
    DashboardOut,
    Envelope,
    ProductPerformanceOut,
)
from app.core.envelope import ok
from app.models.market import Benchmark
from app.services import holding_returns, totals
from app.services import performance as service

router = APIRouter(tags=["performance"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
OnDate = Annotated[date | None, Query(alias="date", description="As-of date; default today")]


@router.get(
    "/clients/{client_id}/performance", response_model=Envelope[ClientPerformanceOut], **OUT
)
async def client_performance(
    client_id: uuid.UUID,
    auth: Reader,
    db: DbSession,
    as_of: OnDate = None,
    level: Annotated[
        Literal["holding", "asset_class"] | None,
        Query(
            description="Rows of this level only; default the client, holders, sleeves, accounts"
        ),
    ] = None,
) -> Any:
    if level is not None:
        return ok(await holding_returns.client_holdings(db, client_id, level, as_of))
    return ok(await service.client_performance(db, client_id, as_of))


@router.get(
    "/products/{product_id}/performance", response_model=Envelope[ProductPerformanceOut], **OUT
)
async def product_performance(
    product_id: uuid.UUID, auth: Reader, db: DbSession, as_of: OnDate = None
) -> Any:
    return ok(await totals.product_performance(db, product_id, as_of))


@router.get("/firm/dashboard", response_model=Envelope[DashboardOut], **OUT)
async def firm_dashboard(auth: Reader, db: DbSession) -> Any:
    return ok(await totals.dashboard(db, auth.role))


@router.get("/benchmarks", response_model=Envelope[list[BenchmarkOut]], **OUT)
async def list_benchmarks(auth: Reader, db: DbSession) -> Any:
    rows = await db.execute(
        select(Benchmark.id, Benchmark.name)
        .where(Benchmark.is_deleted.is_(False))
        .order_by(Benchmark.name)
    )
    return ok([{"id": str(key), "name": name} for key, name in rows.tuples()])
