"""Admin → Restore (PLAN.md §17 admin table, M11, §22.5). Admin only."""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Query, Request
from pydantic import StringConstraints

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, ApiModel, DeletedRecordOut, Envelope
from app.core.envelope import ok
from app.services import deleted_records as service
from app.services.deleted_records import EntityType

router = APIRouter(prefix="/admin", tags=["admin-restore"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
# No NUL: neither the audit log nor the database takes one.
Reason = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=3, max_length=1000, pattern=r"^[^\x00]*$"
    ),
]  # fmt: skip


class RestoreRecordBody(ApiModel):
    entity_type: EntityType
    id: uuid.UUID
    reason: Reason


@router.get("/deleted", response_model=Envelope[list[DeletedRecordOut]], **OUT)
async def list_deleted(
    auth: Admin,
    db: DbSession,
    entity_type: EntityType | None = None,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    """Soft-deleted records, the newest deletion first. Holdings are restored as versions."""
    rows, total = await service.list_deleted(db, entity_type, page=page, page_size=page_size)
    return ok(rows, meta={"page": page, "pageSize": page_size, "total": total})


@router.post("/restore", response_model=Envelope[None], **OUT)
async def restore_record(
    body: RestoreRecordBody, auth: Admin, request: Request, db: DbSession
) -> Any:
    name = await service.restore(
        db, request_info(request), auth, body.entity_type, body.id, body.reason
    )
    return ok(None, f"{name} restored.")
