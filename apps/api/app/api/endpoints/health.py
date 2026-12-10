"""Liveness and readiness probes. Public, and they reveal no details (PLAN.md §17.2)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from app.api.deps import public
from app.core.envelope import ok

router = APIRouter(tags=["health"], dependencies=[public()])


@router.get("/health")
async def health() -> dict[str, Any]:
    return ok({"status": "ok"})


@router.get("/health/ready")
async def ready() -> dict[str, Any]:
    # Database and file-store checks are added with the database (step 3).
    return ok({"status": "ok"})
