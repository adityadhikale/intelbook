"""Uploads (PLAN.md M4, §17.2). Admin and Analyst.

The file is sent as the raw request body (Content-Type application/octet-stream) with its name
in `filename`; the answer comes at once and the worker reads the file. Poll `GET /uploads/{id}`
until the status is `review_required` or `failed`.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request

from app.api.deps import (
    AuthContext,
    DbSession,
    Role,
    get_file_store,
    request_info,
    require_role,
)
from app.api.schemas import (
    OUT,
    Envelope,
    UploadChangeOut,
    UploadIssueOut,
    UploadOut,
    UploadReviewOut,
)
from app.core.envelope import ok
from app.core.errors import AppError
from app.services import uploads as service
from app.storage.file_store import FileStore

router = APIRouter(prefix="/uploads", tags=["uploads"])

Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Store = Annotated[FileStore, Depends(get_file_store)]


async def _body(request: Request) -> bytes:
    """The body, refused as soon as it passes the size limit (the rest is not read)."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > service.MAX_BYTES:
        raise AppError(413, "File is too large (max 25 MB / 20,000 rows).", [{"code": "E-002"}])
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > service.MAX_BYTES:
            raise AppError(413, "File is too large (max 25 MB / 20,000 rows).", [{"code": "E-002"}])
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("", status_code=201, response_model=Envelope[UploadOut], **OUT)
async def submit_upload(
    request: Request,
    auth: Writer,
    db: DbSession,
    store: Store,
    filename: Annotated[str, Query(min_length=1, max_length=255)],
) -> Any:
    """Send the .xlsx file as the request body."""
    data = await _body(request)
    upload = await service.receive(
        db, store, request_info(request), auth, filename=filename, data=data
    )
    row = await service.get_upload(db, upload.id)
    return ok(service.upload_view(row), "Upload received.")


@router.get("", response_model=Envelope[list[UploadOut]], **OUT)
async def list_uploads(
    auth: Writer,
    db: DbSession,
    client_id: uuid.UUID | None = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> Any:
    rows, total = await service.list_uploads(
        db, client_id=client_id, page=page, page_size=page_size
    )
    return ok(
        [service.upload_view(r) for r in rows],
        meta={"page": page, "pageSize": page_size, "total": total},
    )


@router.get("/{upload_id}", response_model=Envelope[UploadOut], **OUT)
async def get_upload(upload_id: uuid.UUID, auth: Writer, db: DbSession) -> Any:
    return ok(service.upload_view(await service.get_upload(db, upload_id)))


@router.get("/{upload_id}/issues", response_model=Envelope[list[UploadIssueOut]], **OUT)
async def list_issues(upload_id: uuid.UUID, auth: Writer, db: DbSession) -> Any:
    return ok([service.issue_view(i) for i in await service.list_issues(db, upload_id)])


@router.get("/{upload_id}/review", response_model=Envelope[UploadReviewOut], **OUT)
async def get_review(upload_id: uuid.UUID, auth: Writer, db: DbSession) -> Any:
    """Totals per account (before and after), change counts per sheet, issue counts."""
    return ok(await service.review(db, upload_id))


@router.get("/{upload_id}/changes", response_model=Envelope[list[UploadChangeOut]], **OUT)
async def list_changes(
    upload_id: uuid.UUID,
    auth: Writer,
    db: DbSession,
    sheet: str | None = None,
    change_type: str | None = None,  # added, updated, unchanged or removed
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Any:
    """The staged changes, by sheet and kind, with old and new values."""
    rows, total = await service.list_changes(
        db, upload_id, sheet=sheet, change_type=change_type, page=page, page_size=page_size
    )
    return ok(rows, meta={"page": page, "pageSize": page_size, "total": total})
