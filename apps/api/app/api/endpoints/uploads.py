"""Uploads (PLAN.md M4, §17.2). Admin and Analyst.

The file is sent as the raw request body (Content-Type application/octet-stream) with its name
in `filename`; the answer comes at once and the worker reads the file. Poll `GET /uploads/{id}`
until the status is `review_required` or `failed`.
"""

from __future__ import annotations

import logging
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response

from app.api.deps import (
    AuthContext,
    DbSession,
    Role,
    get_file_store,
    get_pan_guard,
    limit_user,
    request_info,
    require_role,
)
from app.api.schemas import (
    OUT,
    Envelope,
    UploadAcknowledgedOut,
    UploadAcknowledgeIn,
    UploadChangeOut,
    UploadDecisionIn,
    UploadDiscardIn,
    UploadIssueOut,
    UploadMissingIn,
    UploadNewClientIn,
    UploadOut,
    UploadReviewOut,
    UploadStaleOverrideIn,
)
from app.core.envelope import ok
from app.core.errors import AppError
from app.core.security.pan import PanGuard
from app.services import upload_actions as actions
from app.services import upload_commit as commits
from app.services import uploads as service
from app.services.template_versions import accepted_specs
from app.storage.file_store import FileStore
from app.template.reader import SpecLoader
from app.template.spec import TemplateSpecError

logger = logging.getLogger("intelbook.uploads")

router = APIRouter(prefix="/uploads", tags=["uploads"])

Writer = Annotated[AuthContext, require_role(Role.ANALYST)]
Admin = Annotated[AuthContext, require_role(Role.ADMIN)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Store = Annotated[FileStore, Depends(get_file_store)]
Pans = Annotated[PanGuard, Depends(get_pan_guard)]


async def _specs(request: Request, db: DbSession) -> SpecLoader:
    """The template versions a file may have, read before the work starts."""
    try:
        return await accepted_specs(db, request.app.state.settings.template_spec_dir)
    except TemplateSpecError:
        logger.exception("Template spec")
        raise AppError(503, "The template is not available. Try again shortly.") from None


async def _body(request: Request, limit_mb: int) -> bytes:
    """The body, refused as soon as it passes the size limit (the rest is not read)."""
    limit = limit_mb * service.MB
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > limit:
        raise service.too_large(limit_mb)
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise service.too_large(limit_mb)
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
    limit_user(request, auth, "upload")
    limit_mb = await service.max_mb(db)
    data = await _body(request, limit_mb)
    upload = await service.receive(
        db, store, request_info(request), auth, filename=filename, data=data, limit_mb=limit_mb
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
    data = await service.review(db, upload_id)
    upload = (await service.get_upload(db, upload_id)).upload
    data["blockers"] = [b.view() for b in await commits.blockers(db, upload)]
    return ok(data)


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


@router.post(
    "/{upload_id}/issues/{issue_id}/acknowledge",
    response_model=Envelope[UploadAcknowledgedOut],
    **OUT,
)
async def acknowledge_issue(
    upload_id: uuid.UUID, issue_id: uuid.UUID, request: Request, auth: Writer, db: DbSession
) -> Any:
    n = await actions.acknowledge(
        db, request_info(request), auth, upload_id, issue_id=issue_id, code=None
    )
    return ok({"acknowledged": n}, "Warning acknowledged.")


@router.post(
    "/{upload_id}/issues/acknowledge", response_model=Envelope[UploadAcknowledgedOut], **OUT
)
async def acknowledge_code(
    upload_id: uuid.UUID,
    body: UploadAcknowledgeIn,
    request: Request,
    auth: Writer,
    db: DbSession,
) -> Any:
    """Acknowledge every warning of one code in one go."""
    n = await actions.acknowledge(
        db, request_info(request), auth, upload_id, issue_id=None, code=body.code
    )
    return ok({"acknowledged": n}, "Warnings acknowledged.")


@router.post("/{upload_id}/matches/{change_id}", response_model=Envelope[UploadChangeOut], **OUT)
async def decide_match(
    upload_id: uuid.UUID,
    change_id: uuid.UUID,
    body: UploadDecisionIn,
    request: Request,
    auth: Writer,
    db: DbSession,
) -> Any:
    """Pick the instrument for a line, or create a new one. It takes effect when the checks are
    run again (`reprocess`)."""
    change = await actions.decide(
        db,
        request_info(request),
        auth,
        upload_id,
        change_id,
        action=body.action,
        instrument_id=body.instrument_id,
    )
    rows, _ = await service.list_changes(
        db, upload_id, sheet=None, change_type=None, page=1, page_size=1, change_id=change.id
    )
    return ok(rows[0], "Decision saved.")


@router.post("/{upload_id}/missing/{change_id}", response_model=Envelope[UploadChangeOut], **OUT)
async def tick_missing(
    upload_id: uuid.UUID,
    change_id: uuid.UUID,
    body: UploadMissingIn,
    auth: Writer,
    db: DbSession,
) -> Any:
    """Tick or untick "make inactive / archive" for an item that is missing from the file."""
    change = await actions.tick_missing(db, upload_id, change_id, body.apply, auth.role)
    rows, _ = await service.list_changes(
        db, upload_id, sheet=None, change_type=None, page=1, page_size=1, change_id=change.id
    )
    return ok(rows[0], "Saved.")


@router.post("/{upload_id}/stale-override", response_model=Envelope[UploadOut], **OUT)
async def stale_override(
    upload_id: uuid.UUID,
    body: UploadStaleOverrideIn,
    request: Request,
    auth: Admin,
    db: DbSession,
) -> Any:
    await actions.override_stale(db, request_info(request), auth, upload_id, body.reason)
    return ok(service.upload_view(await service.get_upload(db, upload_id)), "Override recorded.")


@router.post("/{upload_id}/new-client", response_model=Envelope[UploadOut], **OUT)
async def create_new_client(
    upload_id: uuid.UUID,
    body: UploadNewClientIn,
    request: Request,
    auth: Writer,
    db: DbSession,
    store: Store,
) -> Any:
    """Confirm "Create new client CCL-xxxxxx?": the client is made from the file's Client sheet
    with the business lines given, and the checks start again against it."""
    load_spec = await _specs(request, db)
    await actions.create_client_from_upload(
        db,
        store,
        load_spec,
        request_info(request),
        auth,
        upload_id,
        [(v.business_line, v.category) for v in body.business_lines],
    )
    return ok(service.upload_view(await service.get_upload(db, upload_id)), "Client created.")


@router.post("/{upload_id}/reprocess", response_model=Envelope[UploadOut], **OUT)
async def reprocess(upload_id: uuid.UUID, auth: Writer, db: DbSession) -> Any:
    """Run the checks again on the same file, keeping decisions and acknowledgements."""
    await actions.reprocess(db, upload_id)
    return ok(service.upload_view(await service.get_upload(db, upload_id)), "Checks started.")


@router.get(
    "/{upload_id}/error-file",
    response_class=Response,
    responses={200: {"content": {XLSX: {}}, "description": "The workbook with problems marked."}},
)
async def error_file(
    upload_id: uuid.UUID, request: Request, auth: Writer, db: DbSession, store: Store
) -> Response:
    name, content = await actions.error_file(db, store, request_info(request), auth, upload_id)
    ascii_name = name.encode("ascii", "replace").decode().replace('"', "").replace("?", "_")
    return Response(
        content,
        media_type=XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"',
            "Cache-Control": "no-store",
        },
    )


@router.post("/{upload_id}/commit", response_model=Envelope[UploadOut], **OUT)
async def commit_upload(
    upload_id: uuid.UUID, request: Request, auth: Writer, db: DbSession, store: Store, pans: Pans
) -> Any:
    """Apply the upload: one transaction, 409 when anything is not met or the data changed."""
    load_spec = await _specs(request, db)
    await commits.commit(
        db,
        store,
        load_spec,
        request_info(request),
        auth,
        upload_id,
        pans,
    )
    return ok(service.upload_view(await service.get_upload(db, upload_id)), "Upload committed.")


@router.post("/{upload_id}/discard", response_model=Envelope[UploadOut], **OUT)
async def discard_upload(
    upload_id: uuid.UUID, body: UploadDiscardIn, request: Request, auth: Writer, db: DbSession
) -> Any:
    await commits.discard(db, request_info(request), auth, upload_id, body.reason)
    return ok(service.upload_view(await service.get_upload(db, upload_id)), "Upload discarded.")
