"""Top-level API router. Every endpoint lives under /api/v1/intelbook (PLAN.md §17.1)."""

from fastapi import APIRouter

from app.api.endpoints import health

API_PREFIX = "/api/v1/intelbook"

api_router = APIRouter(prefix=API_PREFIX)
api_router.include_router(health.router)
