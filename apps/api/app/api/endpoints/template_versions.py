"""Admin → Template versions (PLAN.md §17.2 Templates, M11, §9.7). Admin only."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Request

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, ApiModel, Envelope, TemplateVersionOut
from app.core.envelope import ok
from app.services import template_versions as service

router = APIRouter(prefix="/template/versions", tags=["template-versions"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]


class TemplateVersionIn(ApiModel):
    spec: dict[str, Any]


class TemplateVersionChange(ApiModel):
    """A version stops being current only when another becomes it, so false is not taken."""

    is_current: Literal[True] | None = None
    accepted_for_upload: bool | None = None


@router.get("", response_model=Envelope[list[TemplateVersionOut]], **OUT)
async def list_versions(auth: Admin, request: Request, db: DbSession) -> Any:
    directory = request.app.state.settings.template_spec_dir
    return ok(await service.list_versions(db, directory))


@router.post("", response_model=Envelope[list[TemplateVersionOut]], status_code=201, **OUT)
async def add_version(body: TemplateVersionIn, auth: Admin, request: Request, db: DbSession) -> Any:
    """Add a compatible version. It is accepted for upload and not yet current."""
    directory = request.app.state.settings.template_spec_dir
    version = await service.add_version(db, request_info(request), auth, directory, body.spec)
    return ok(await service.list_versions(db, directory), f"{version} added.")


@router.put("/{version_id}", response_model=Envelope[list[TemplateVersionOut]], **OUT)
async def change_version(
    version_id: uuid.UUID, body: TemplateVersionChange, auth: Admin, request: Request, db: DbSession
) -> Any:
    await service.change_version(
        db, request_info(request), auth, version_id,
        make_current=bool(body.is_current), accepted=body.accepted_for_upload,
    )  # fmt: skip
    directory = request.app.state.settings.template_spec_dir
    return ok(await service.list_versions(db, directory), "Template version saved.")
