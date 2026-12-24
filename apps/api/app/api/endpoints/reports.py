"""Client reports (PLAN.md §17.2 Reports, M10). All roles.

`POST /clients/{id}/reports` answers at once; the worker makes the files. Poll
`GET /reports/{id}` until the status is `ready` or `failed`, then ask for a download link.
"""

from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field

from app.api.deps import (
    AuthContext,
    DbSession,
    Role,
    get_file_store,
    request_info,
    require_role,
)
from app.api.schemas import OUT, ApiModel, Envelope, ReportLinkOut, ReportOut
from app.core.envelope import ok
from app.core.ratelimit import RateLimiter
from app.services import reports as service
from app.storage.file_store import FileStore

router = APIRouter(tags=["reports"])

Reader = Annotated[AuthContext, require_role(Role.VIEWER)]
Store = Annotated[FileStore, Depends(get_file_store)]
Format = Literal["pdf", "xlsx"]
Page = Annotated[int, Query(ge=1)]
PageSize = Annotated[int, Query(ge=1, le=200)]


class ReportIn(ApiModel):
    """No date: the newest holdings. No sections: the usual ones. The cover and the disclaimer
    are in every report."""

    report_date: date | None = None
    sections: list[str] | None = Field(default=None, max_length=20)
    formats: list[Format] = Field(min_length=1, max_length=2)


@router.post(
    "/clients/{client_id}/reports",
    status_code=202,
    response_model=Envelope[list[ReportOut]],
    **OUT,
)
async def generate_report(
    client_id: uuid.UUID, body: ReportIn, request: Request, auth: Reader, db: DbSession
) -> Any:
    limiter: RateLimiter = request.app.state.rate_limits["report"]
    limiter.check(f"user:{auth.user.id}")
    made = await service.request(
        db, request_info(request), auth, client_id,
        report_date=body.report_date, sections=body.sections, formats=list(body.formats),
    )  # fmt: skip
    return ok(made, "Report requested.")


@router.get("/clients/{client_id}/reports", response_model=Envelope[list[ReportOut]], **OUT)
async def client_reports(
    client_id: uuid.UUID, auth: Reader, db: DbSession, page: Page = 1, page_size: PageSize = 50
) -> Any:
    rows, total = await service.archive(db, client_id=client_id, page=page, page_size=page_size)
    return ok(rows, meta={"page": page, "pageSize": page_size, "total": total})


@router.get("/reports", response_model=Envelope[list[ReportOut]], **OUT)
async def list_reports(
    auth: Reader,
    db: DbSession,
    client_id: uuid.UUID | None = None,
    format: Format | None = None,
    status: Literal["queued", "generating", "ready", "failed"] | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: Page = 1,
    page_size: PageSize = 50,
) -> Any:
    """The archive across clients, newest first."""
    rows, total = await service.archive(
        db, client_id=client_id, fmt=format, status=status, date_from=date_from, date_to=date_to,
        page=page, page_size=page_size,
    )  # fmt: skip
    return ok(rows, meta={"page": page, "pageSize": page_size, "total": total})


@router.get("/reports/{report_id}", response_model=Envelope[ReportOut], **OUT)
async def get_report(report_id: uuid.UUID, auth: Reader, db: DbSession) -> Any:
    return ok(await service.get(db, report_id))


@router.get("/reports/{report_id}/download", response_model=Envelope[ReportLinkOut], **OUT)
async def download_report(
    report_id: uuid.UUID, request: Request, auth: Reader, db: DbSession, store: Store
) -> Any:
    """A link to the file, good for 60 minutes. Every request for one is audited."""
    return ok(await service.download(db, store, request_info(request), auth, report_id))
