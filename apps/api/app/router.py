"""Top-level API router. Every endpoint lives under /api/v1/intelbook (PLAN.md §17.1)."""

from fastapi import APIRouter

from app.api.endpoints import (
    accounts,
    admin_audit,
    admin_market_data,
    admin_restore,
    admin_settings,
    admin_users,
    advisory,
    auth,
    boards,
    client_views,
    clients,
    files,
    firm_views,
    health,
    holders,
    holding_lines,
    instruments,
    performance,
    portfolio,
    products,
    reports,
    snapshots,
    template_versions,
    templates,
    uploads,
)
from app.router_paths import API_PREFIX

__all__ = ["API_PREFIX", "api_router"]

api_router = APIRouter(prefix=API_PREFIX)
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin_users.router)
api_router.include_router(admin_settings.router)
api_router.include_router(admin_audit.router)
api_router.include_router(admin_market_data.router)
api_router.include_router(admin_restore.router)
api_router.include_router(clients.router)
api_router.include_router(holders.router)
api_router.include_router(accounts.router)
api_router.include_router(products.router)
api_router.include_router(snapshots.router)
api_router.include_router(portfolio.router)
api_router.include_router(performance.router)
api_router.include_router(advisory.router)
api_router.include_router(client_views.router)
api_router.include_router(firm_views.router)
api_router.include_router(boards.router)
api_router.include_router(holding_lines.router)
api_router.include_router(instruments.router)
api_router.include_router(templates.router)
api_router.include_router(template_versions.router)
api_router.include_router(uploads.router)
api_router.include_router(reports.router)
api_router.include_router(files.router)
