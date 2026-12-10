"""Top-level API router. Every endpoint lives under /api/v1/intelbook."""

from fastapi import APIRouter

API_PREFIX = "/api/v1/intelbook"

api_router = APIRouter(prefix=API_PREFIX)


@api_router.get("/health", tags=["health"])
async def health() -> dict[str, str]:
    """Liveness probe. Public and returns no details."""
    return {"status": "ok"}
