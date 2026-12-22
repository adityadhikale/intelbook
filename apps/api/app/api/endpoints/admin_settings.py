"""Admin → Settings (PLAN.md §17 admin table, M11, §18.10). Admin only."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Request

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, Envelope, SettingOut, SettingsIn
from app.core.envelope import ok
from app.services import app_settings as service

router = APIRouter(prefix="/admin/settings", tags=["admin-settings"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]


@router.get("", response_model=Envelope[list[SettingOut]], **OUT)
async def list_settings(auth: Admin, db: DbSession) -> Any:
    return ok(await service.list_settings(db))


@router.put("", response_model=Envelope[list[SettingOut]], **OUT)
async def update_settings(body: SettingsIn, auth: Admin, request: Request, db: DbSession) -> Any:
    """Change one or more settings, all or none."""
    changed = await service.update_settings(db, request_info(request), auth, body.values)
    return ok(
        await service.list_settings(db), "Settings saved." if changed else "Nothing to change."
    )
