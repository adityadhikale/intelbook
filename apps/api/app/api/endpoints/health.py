"""Liveness and readiness probes. Public, and they reveal no details (PLAN.md §17.2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import public
from app.api.schemas import OUT, Envelope, Status
from app.core.envelope import ok
from app.core.errors import AppError
from app.db.session import database_ready

router = APIRouter(tags=["health"], dependencies=[public()])


@router.get("/health", response_model=Envelope[Status], **OUT)
async def health() -> dict[str, Any]:
    return ok({"status": "ok"})


@router.get("/health/ready", response_model=Envelope[Status], **OUT)
async def ready(request: Request) -> dict[str, Any]:
    if not await database_ready(request.app.state.engine):
        raise AppError(503, "Not ready.")
    return ok({"status": "ok"})
