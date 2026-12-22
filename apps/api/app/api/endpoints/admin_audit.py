"""Admin → Audit log (PLAN.md §17 admin table, M11). Admin only."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app.api.deps import AuthContext, DbSession, Role, request_info, require_role
from app.api.schemas import OUT, AuditEntryOut, AuditOptionsOut, Envelope
from app.core.envelope import ok
from app.services import audit_search as service
from app.services.audit_search import AuditFilter
from app.services.clients import IST

router = APIRouter(prefix="/admin/audit-log", tags=["admin-audit"])

Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
# Codes only: a NUL or other stray character is refused here, not by the database.
# A mistyped Client ID simply finds nothing.
ClientCode = Annotated[str | None, Query(max_length=100, pattern=r"^[^\x00]*$")]
Word = Annotated[str | None, Query(max_length=100, pattern=r"^[A-Za-z0-9_ -]*$")]
Day = Annotated[date | None, Query(ge=date(2000, 1, 1), le=date(2100, 12, 31))]
CSV = "text/csv"


def _filter(
    user_id: uuid.UUID | None = None,
    event_type: Word = None,
    entity_type: Word = None,
    entity_id: uuid.UUID | None = None,
    client_code: ClientCode = None,
    date_from: Day = None,
    date_to: Day = None,
) -> AuditFilter:
    return AuditFilter(user_id, event_type, entity_type, entity_id, client_code, date_from, date_to)


Filter = Annotated[AuditFilter, Depends(_filter)]


@router.get("", response_model=Envelope[list[AuditEntryOut]], **OUT)
async def search_audit(
    auth: Admin,
    db: DbSession,
    where: Filter,
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    """Newest first. Dates are days in India, both included."""
    rows, total = await service.search(db, where, page=page, page_size=page_size)
    return ok(rows, meta={"page": page, "pageSize": page_size, "total": total})


@router.get("/options", response_model=Envelope[AuditOptionsOut], **OUT)
async def audit_options(auth: Admin, db: DbSession) -> Any:
    return ok(await service.options(db))


@router.get("/export", response_class=Response, responses={200: {"content": {CSV: {}}}})
async def export_audit(auth: Admin, request: Request, db: DbSession, where: Filter) -> Response:
    """The matching rows as CSV. The export is itself audited."""
    content = await service.export_csv(db, request_info(request), auth, where)
    name = f"IntelBook_audit-log_{datetime.now(IST):%Y-%m-%d}.csv"
    return Response(
        content,
        media_type=CSV,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )
