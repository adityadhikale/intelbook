"""Template downloads (PLAN.md M3, §9.5, §17). Admin and Analyst. The file is made on request
and sent straight back; it is not stored. A download that holds client data is audited."""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from fastapi.responses import Response

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.core.errors import AppError
from app.services import template_export
from app.template.spec import LoadedSpec, TemplateSpecError, load_spec

router = APIRouter(tags=["templates"])

Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Mode = Literal["blank", "current", "next"]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FILE_RESPONSE: dict[int | str, dict[str, Any]] = {200: {"content": {XLSX: {}}}}


def _spec(request: Request) -> LoadedSpec:
    try:
        return load_spec(request.app.state.settings.template_spec_dir)
    except TemplateSpecError:
        raise AppError(503, "The template is not available. Try again shortly.") from None


async def _send(
    request: Request, db: DbSession, auth: AuthContext, mode: Mode, client_id: uuid.UUID | None
) -> Response:
    name, content = await template_export.export_template(
        db, request_info(request), auth, _spec(request), mode=mode, client_id=client_id
    )
    return Response(
        content,
        media_type=XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/template", response_class=Response, responses=FILE_RESPONSE)
async def download_blank(request: Request, auth: Writer, db: DbSession) -> Response:
    """A blank template for a client that is not in IntelBook yet."""
    return await _send(request, db, auth, "blank", None)


@router.get("/clients/{client_id}/template", response_class=Response, responses=FILE_RESPONSE)
async def download_for_client(
    client_id: uuid.UUID,
    request: Request,
    auth: Writer,
    db: DbSession,
    mode: Annotated[Mode, Query()] = "blank",
) -> Response:
    return await _send(request, db, auth, mode, client_id)
