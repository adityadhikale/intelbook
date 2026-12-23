"""What a person does on the review screen (PLAN.md §10.3, §10.5): acknowledge warnings, decide
an instrument, override the stale-file check, ask for the checks to be run again, and download
the file with the problems marked. Each is audited."""

from __future__ import annotations

import asyncio
import io
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from openpyxl import load_workbook
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.roles import Role
from app.models.instrument import Instrument
from app.models.upload import Upload, UploadChange, UploadIssue
from app.models.user import User
from app.services import clients as clients_service
from app.services import jobs
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.upload_processing import CLIENT_ID
from app.services.uploads import get_upload
from app.storage.file_store import FileStore, FileStoreError
from app.template.reader import read_workbook
from app.template.spec import LoadedSpec

# Rows a person can decide: holdings lines the matcher could not settle on its own.
DECIDABLE = ("holdings_snapshot",)
NOT_ACKNOWLEDGEABLE = {"W-002"}  # the stale-file check is cleared by an Admin, not acknowledged
MAX_REASON = 500
MAX_MARKED_BYTES = 10 * 1024 * 1024  # larger files are marked in the person's own copy
_MARKING = asyncio.Semaphore(2)  # the workbook is held whole in memory while it is marked
RED = PatternFill("solid", start_color="FFC7CE", end_color="FFC7CE")
AMBER = PatternFill("solid", start_color="FFEB9C", end_color="FFEB9C")


def _event(
    kind: str,
    upload: Upload,
    ctx: RequestInfo,
    auth: AuthContext,
    after: dict[str, Any],
    reason: str | None = None,
) -> AuditEvent:
    return AuditEvent(
        event_type=kind,
        entity_type="upload",
        entity_id=upload.id,
        client_id=upload.client_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        after_state=after,
        reason=reason,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


async def _open(db: AsyncSession, upload_id: uuid.UUID) -> Upload:
    """The upload, locked, and only while it is waiting for review."""
    await get_upload(db, upload_id)
    upload = (
        await db.execute(
            select(Upload)
            .where(Upload.id == upload_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if upload.status != "review_required":
        raise AppError(409, "This upload is not waiting for review.")
    return upload


async def acknowledge(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
    *,
    issue_id: uuid.UUID | None,
    code: str | None,
) -> int:
    """Acknowledge one warning, or every warning of one code. Returns how many were newly
    acknowledged. Errors, decisions and notes cannot be acknowledged."""
    upload = await _open(db, upload_id)
    where = [UploadIssue.upload_id == upload_id, UploadIssue.run_no == upload.run_no]
    if issue_id is not None:
        where.append(UploadIssue.id == issue_id)
    elif code:
        where.append(UploadIssue.code == code)
    else:
        raise AppError(422, "Say which warning to acknowledge.")
    issues = list((await db.execute(select(UploadIssue).where(*where))).scalars())
    if not issues:
        raise AppError(404, "Warning not found.")
    for issue in issues:
        if issue.level != "warning":
            raise AppError(422, "Only warnings can be acknowledged.", [{"code": issue.code}])
        if issue.code in NOT_ACKNOWLEDGEABLE:
            raise AppError(
                422,
                "A stale file cannot be acknowledged: re-download it, or ask an Admin to override.",
                [{"code": issue.code}],
            )
    now = datetime.now(UTC)
    fresh = [i for i in issues if i.acknowledged_at is None]
    for issue in fresh:
        issue.acknowledged_by = auth.user.id
        issue.acknowledged_at = now
    if fresh:
        await write_audit(
            db,
            _event(
                "WARNING_ACKNOWLEDGED",
                upload,
                ctx,
                auth,
                {"codes": sorted({i.code for i in fresh}), "count": len(fresh)},
            ),
        )
    await db.commit()
    return len(fresh)


async def decide(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
    change_id: uuid.UUID,
    *,
    action: str,
    instrument_id: uuid.UUID | None,
) -> UploadChange:
    """Pick the instrument for a line, or choose to create a new one. The decision is saved on
    the line and takes effect the next time the checks are run (reprocess)."""
    upload = await _open(db, upload_id)
    change = (
        await db.execute(
            select(UploadChange).where(
                UploadChange.id == change_id,
                UploadChange.upload_id == upload_id,
                UploadChange.run_no == upload.run_no,
            )
        )
    ).scalar_one_or_none()
    if change is None or change.row_number is None:
        raise AppError(404, "Line not found.")
    if change.entity_type != "holding_line":
        raise AppError(422, "Only a holding can be matched to an instrument.")
    decision: dict[str, Any]
    if action == "pick":
        if instrument_id is None:
            raise AppError(422, "Choose an instrument.", [{"field": "instrumentId"}])
        instrument = await db.get(Instrument, instrument_id)
        if instrument is None or instrument.is_deleted:
            raise AppError(404, "Instrument not found.")
        if instrument.status == "merged":
            raise AppError(422, "That instrument has been merged into another. Choose the other.")
        decision = {"action": "pick", "instrumentId": str(instrument.id)}
    elif action == "create":
        decision = {"action": "create"}
    else:
        raise AppError(422, "Unknown decision.", [{"field": "action"}])
    change.decision = {**decision, "applied": False}
    change.decided_by = auth.user.id
    change.decided_at = datetime.now(UTC)
    await write_audit(
        db,
        _event(
            "MATCH_DECIDED",
            upload,
            ctx,
            auth,
            {"sheet": change.sheet_name, "row": change.row_number, **decision},
        ),
    )
    await db.commit()
    return change


async def tick_missing(
    db: AsyncSession, upload_id: uuid.UUID, change_id: uuid.UUID, apply: bool, role: Role
) -> UploadChange:
    """Mark (or unmark) an item that is in IntelBook but not in the file to be made inactive or
    archived when the upload is committed. Unmarked by default."""
    upload = await _open(db, upload_id)
    change = (
        await db.execute(
            select(UploadChange).where(
                UploadChange.id == change_id,
                UploadChange.upload_id == upload_id,
                UploadChange.run_no == upload.run_no,
            )
        )
    ).scalar_one_or_none()
    if change is None:
        raise AppError(404, "Item not found.")
    if change.change_type != "missing":
        raise AppError(422, "Only an item missing from the file can be marked.")
    if apply and change.entity_type == "holder" and role != Role.ADMIN:
        raise AppError(403, "Only an Admin can remove a holder.")  # as in the portal
    change.apply_missing = apply
    await db.commit()
    return change


async def override_stale(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, upload_id: uuid.UUID, reason: str
) -> Upload:
    upload = await _open(db, upload_id)
    reason = reason.strip()
    if not reason:
        raise AppError(422, "Give a reason.", [{"field": "reason"}])
    if len(reason) > MAX_REASON:
        raise AppError(422, f"Keep the reason under {MAX_REASON} characters.")
    stale = (
        await db.execute(
            select(UploadIssue.id)
            .where(
                UploadIssue.upload_id == upload_id,
                UploadIssue.run_no == upload.run_no,
                UploadIssue.code == "W-002",
            )
            .limit(1)
        )
    ).first()
    if stale is None:
        raise AppError(409, "This file is not flagged as stale.")
    upload.stale_override_by = auth.user.id
    upload.stale_override_reason = reason
    await write_audit(db, _event("STALE_OVERRIDE", upload, ctx, auth, {}, reason=reason))
    await db.commit()
    return upload


async def reprocess(db: AsyncSession, upload_id: uuid.UUID) -> Upload:
    """Run the checks again on the same file as a new run. Decisions and acknowledgements made
    in the run before are kept; the file is not read from the person's disk again."""
    await get_upload(db, upload_id)
    upload = (
        await db.execute(
            select(Upload)
            .where(Upload.id == upload_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if upload.status not in ("review_required", "failed"):
        raise AppError(409, "These checks cannot be run again now.")
    upload.run_no += 1
    upload.stale_override_by = None  # an override was for the data as it was then
    upload.stale_override_reason = None
    upload.status = "uploaded"
    upload.failure_detail = None
    await jobs.enqueue(db, "process_upload", {"upload_id": str(upload_id)}, commit=False)
    await db.commit()
    return upload


async def create_client_from_upload(
    db: AsyncSession,
    store: FileStore,
    load_spec: Callable[[str], LoadedSpec],
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
    lines: list[tuple[str, str | None]],
) -> Upload:
    """The decision "Create new client CCL-xxxxxx?" (PLAN.md §10.2 step 5): the client is made
    from the file's Client sheet, the person chooses the business lines (the sheet has none),
    and the checks run again so the rest of the file is reviewed against the new client. Nothing
    of the file is applied before the commit."""
    upload = await _open(db, upload_id)
    if upload.client_id is not None:
        raise AppError(409, "This file already belongs to a client.")
    if upload.error_count:
        raise AppError(409, "Fix the errors in the file first, then upload it again.")
    open_decision = (
        await db.execute(
            select(UploadIssue.id).where(
                UploadIssue.upload_id == upload.id,
                UploadIssue.run_no == upload.run_no,
                UploadIssue.code == "D-105",
            )
        )
    ).first()
    if open_decision is None:
        raise AppError(409, "This file does not ask for a new client.")
    chosen = clients_service.validate_lines(lines)
    try:
        data = await store.get(upload.storage_path)
    except FileStoreError:
        raise AppError(503, "The file could not be read. Try again shortly.") from None
    result = await asyncio.to_thread(read_workbook, data, load_spec)
    if (issue := result.structure_issue) is not None:
        raise AppError(409, issue.message, [{"code": issue.code}])
    rows = result.sheets.get("Client") or []
    code = result.meta.get("client_code") or (rows[0].values.get("client_code") if rows else None)
    if not rows or not code or not CLIENT_ID.fullmatch(str(code)):
        raise AppError(409, "The Client sheet does not give a Client ID.")
    values = rows[0].values
    manager_id: uuid.UUID | None = None
    if values.get("relationship_manager"):
        name = str(values["relationship_manager"]).strip()
        found = list(
            (
                await db.execute(
                    select(User).where(User.full_name == name, User.is_active.is_(True))
                )
            ).scalars()
        )
        if len(found) != 1:
            raise AppError(409, f"{name} is not exactly one active IntelBook user.")
        manager_id = found[0].id
    upload_key = upload.id
    await db.commit()  # nothing changed yet: release the upload row; create_client commits
    try:
        made = await clients_service.create_client(
            db,
            ctx,
            auth,
            client_code=str(code),
            name=str(values.get("name") or "").strip(),
            client_type=str(values.get("client_type") or ""),
            status=str(values.get("status") or ""),
            onboarding_date=values.get("onboarding_date"),
            relationship_manager_id=manager_id,
            risk_profile=values.get("risk_profile"),
            notes=(str(values["notes"]).strip() or None) if values.get("notes") else None,
            business_lines=chosen,
        )
    except AppError as exc:
        if exc.status_code == 409:
            raise AppError(
                409,
                f"Client ID {code} is already in use (or belonged to a deleted client). "
                "If the client exists, run the checks again.",
            ) from None
        raise
    # The client is made: link it whatever happened to the upload meanwhile.
    upload = (
        await db.execute(
            select(Upload)
            .where(Upload.id == upload_key)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    if upload.client_id is None:
        upload.client_id = made.client.id
        await write_audit(
            db,
            _event(
                "UPLOAD_NEW_CLIENT",
                upload,
                ctx,
                auth,
                {"clientCode": made.client.client_code, "lines": sorted(chosen)},
            ),
        )
    await db.commit()
    return await reprocess(db, upload_key)


def _mark(data: bytes, issues: list[tuple[str | None, int | None, str | None, str, str]]) -> bytes:
    """Colour the cells the issues point to (red for an error, amber for a warning) and put the
    message on the cell. A row-wide issue colours the whole row."""
    wb = load_workbook(io.BytesIO(data))
    for sheet, row, column, level, message in issues:
        if sheet is None or sheet not in wb.sheetnames or row is None:
            continue
        ws = wb[sheet]
        if row > ws.max_row:
            continue
        fill = RED if level == "error" else AMBER
        cols = [c.column for c in ws[1] if c.value is not None]
        if column:
            wanted = [
                c.column for c in ws[1] if c.value is not None and str(c.value).strip() == column
            ]
            targets = wanted or cols
        else:
            targets = cols
        for col in targets:
            cell = ws.cell(row=row, column=col)
            if cell.fill is not None and cell.fill.start_color.rgb == RED.start_color.rgb:
                continue  # an error already marks it: keep the stronger colour
            cell.fill = fill
        anchor = ws.cell(row=row, column=targets[0] if targets else 1)
        note = f"{message}"
        anchor.comment = Comment(
            f"{anchor.comment.text}\n{note}" if anchor.comment else note, "CREST"
        )
    wb.properties.creator = "CREST"
    wb.properties.lastModifiedBy = "CREST"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


async def error_file(
    db: AsyncSession,
    store: FileStore,
    ctx: RequestInfo,
    auth: AuthContext,
    upload_id: uuid.UUID,
) -> tuple[str, bytes]:
    row = await get_upload(db, upload_id)
    upload = row.upload
    if upload.status not in ("review_required", "failed", "committed", "discarded"):
        raise AppError(409, "This upload is still being read.")
    found = (
        await db.execute(
            select(
                UploadIssue.sheet_name,
                UploadIssue.row_number,
                UploadIssue.column_name,
                UploadIssue.level,
                UploadIssue.message,
            ).where(
                UploadIssue.upload_id == upload_id,
                UploadIssue.run_no == upload.run_no,
                UploadIssue.level.in_(("error", "warning")),
                UploadIssue.row_number.is_not(None),
                UploadIssue.sheet_name.is_not(None),
            )
        )
    ).all()
    if upload.file_size > MAX_MARKED_BYTES:
        raise AppError(
            413,
            "This file is too large to mark here. Use the issue lists on this page.",
        )
    try:
        data = await store.get(upload.storage_path)
    except FileStoreError:
        raise AppError(503, "The file could not be read. Try again shortly.") from None
    issues = [(r[0], r[1], r[2], r[3], r[4]) for r in found]
    async with _MARKING:
        marked = await asyncio.to_thread(_mark, data, issues)
    await write_audit(
        db,
        _event(
            "UPLOAD_FILE_DOWNLOADED",
            upload,
            ctx,
            auth,
            {"kind": "error_file", "marked": len(issues)},
        ),
    )
    await db.commit()
    stem = (upload.original_filename or "upload.xlsx").rsplit(".", 1)[0] or "upload"
    return f"{stem} - problems marked.xlsx", marked
