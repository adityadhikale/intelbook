"""Receiving an upload and reading it back (PLAN.md M4, §10.2 steps 1 to 3, §11.1).

The request only checks the file, stores it unchanged and queues a job; the worker reads it
(`upload_processing`). Admin and Analyst.
"""

from __future__ import annotations

import hashlib
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from io import BytesIO
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.instrument import Instrument
from app.models.upload import CHANGE_TYPES, Upload, UploadBatch, UploadChange, UploadIssue
from app.models.user import User
from app.services import app_settings, jobs
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.storage.file_store import FileStore, FileStoreError

MB = 1024 * 1024
# A zip can claim a huge size from a small file: what it unpacks to is capped too.
MAX_UNPACKED = 400 * 1024 * 1024
ZIP_MAGIC = b"PK\x03\x04"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
BUCKET = "ib-uploads"
# The client is read from the file by the worker, so the file is stored before it is known.
UNASSIGNED = "new"


def _refuse(code: str, message: str, status: int = 400) -> AppError:
    return AppError(status, message, [{"code": code, "detail": message}])


async def max_mb(db: AsyncSession) -> int:
    return await app_settings.whole_number(db, "upload_max_mb")


def too_large(limit_mb: int) -> AppError:
    return _refuse("E-002", f"File is too large (max {limit_mb} MB / 20,000 rows).", 413)


def check_file(filename: str, data: bytes, limit_mb: int) -> None:
    """Receive checks of §10.2 step 1: size, extension, magic bytes, zip content."""
    if len(data) > limit_mb * MB:
        raise too_large(limit_mb)
    if not filename.lower().endswith(".xlsx") or not data.startswith(ZIP_MAGIC):
        raise _refuse("E-001", "Only .xlsx files made from the IntelBook template can be uploaded.")
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            names = {n.lower() for n in archive.namelist()}
            unpacked = sum(i.file_size for i in archive.infolist())
    except zipfile.BadZipFile:
        raise _refuse(
            "E-001", "Only .xlsx files made from the IntelBook template can be uploaded."
        ) from None
    if any(n.endswith("vbaproject.bin") for n in names):
        raise _refuse("E-003", "Macro-enabled files are not accepted.")
    if "xl/workbook.xml" not in names:
        raise _refuse("E-001", "Only .xlsx files made from the IntelBook template can be uploaded.")
    if unpacked > MAX_UNPACKED:
        raise too_large(limit_mb)


def safe_filename(name: str) -> str:
    """The name shown back, not used as a path: no folders, no control characters."""
    base = name.replace("\\", "/").rsplit("/", 1)[-1]
    return "".join(c for c in base if c.isprintable()).strip()[:200] or "upload.xlsx"


async def receive(
    db: AsyncSession,
    store: FileStore,
    ctx: RequestInfo,
    auth: AuthContext,
    *,
    filename: str,
    data: bytes,
    limit_mb: int,
) -> Upload:
    name = safe_filename(filename)
    check_file(name, data, limit_mb)
    upload_id = uuid.uuid4()
    path = f"{BUCKET}/{UNASSIGNED}/{datetime.now(UTC).year}/{upload_id}.xlsx"
    try:
        await store.put(path, data, XLSX)
    except FileStoreError:
        raise AppError(503, "The file could not be stored. Try again shortly.") from None
    upload = Upload(
        id=upload_id,
        uploaded_by=auth.user.id,
        original_filename=name,
        storage_path=path,
        file_size=len(data),
        file_hash=hashlib.sha256(data).hexdigest(),
        status="uploaded",
    )
    db.add(upload)
    await db.flush()
    await write_audit(
        db,
        AuditEvent(
            event_type="UPLOAD_SUBMITTED",
            entity_type="upload",
            entity_id=upload_id,
            user_id=auth.user.id,
            session_id=auth.session.id,
            after_state={"filename": name, "size": len(data), "sha256": upload.file_hash},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    # The job joins the same transaction: the upload and its job exist together or not at all.
    await jobs.enqueue(db, "process_upload", {"upload_id": str(upload_id)}, commit=False)
    await db.commit()
    return upload


@dataclass(frozen=True)
class UploadRow:
    upload: Upload
    client: Client | None
    uploader: User


def _query() -> Any:
    return (
        select(Upload, Client, User)
        .outerjoin(Client, Client.id == Upload.client_id)
        .join(User, User.id == Upload.uploaded_by)
    )


async def get_upload(db: AsyncSession, upload_id: uuid.UUID) -> UploadRow:
    row = (
        await db.execute(
            _query().where(Upload.id == upload_id).execution_options(populate_existing=True)
        )
    ).first()
    if row is None:
        raise AppError(404, "Upload not found.")
    return UploadRow(row[0], row[1], row[2])


async def list_uploads(
    db: AsyncSession, *, client_id: uuid.UUID | None, page: int, page_size: int
) -> tuple[list[UploadRow], int]:
    where = [Upload.client_id == client_id] if client_id else []
    total = (await db.execute(select(func.count()).select_from(Upload).where(*where))).scalar_one()
    rows = (
        await db.execute(
            _query()
            .where(*where)
            .order_by(Upload.uploaded_at.desc(), Upload.id)
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).all()
    return [UploadRow(r[0], r[1], r[2]) for r in rows], int(total)


async def list_issues(db: AsyncSession, upload_id: uuid.UUID) -> list[UploadIssue]:
    run = (await get_upload(db, upload_id)).upload.run_no
    order = {"error": 0, "decision": 1, "warning": 2, "info": 3}
    issues = (
        (
            await db.execute(
                select(UploadIssue)
                .where(UploadIssue.upload_id == upload_id, UploadIssue.run_no == run)
                .order_by(UploadIssue.created_at, UploadIssue.id)
            )
        )
        .scalars()
        .all()
    )
    # Stable: file order within a level, but first of all how many are not listed (x-299).
    return sorted(issues, key=lambda i: (order[i.level], not i.code.endswith("-299")))


def upload_view(row: UploadRow) -> dict[str, Any]:
    u = row.upload
    return {
        "id": str(u.id),
        "clientId": str(u.client_id) if u.client_id else None,
        "clientCode": row.client.client_code if row.client else None,
        "clientName": row.client.name if row.client else None,
        "originalFilename": u.original_filename,
        "fileSize": u.file_size,
        "status": u.status,
        "templateVersion": u.template_version,
        "rowCount": u.row_count,
        "errorCount": u.error_count,
        "warningCount": u.warning_count,
        "addedCount": u.added_count,
        "updatedCount": u.updated_count,
        "removedCount": u.removed_count,
        "missingCount": u.missing_count,
        "uploadedBy": row.uploader.full_name,
        "uploadedAt": u.uploaded_at.isoformat(),
        "processedAt": u.processed_at.isoformat() if u.processed_at else None,
        "failureDetail": u.failure_detail,
        "dataVersion": u.data_version,
        "run": u.run_no,
        "staleOverridden": u.stale_override_by is not None,
        "expired": u.status == "discarded" and u.discarded_by is None,
    }


def issue_view(issue: UploadIssue) -> dict[str, Any]:
    return {
        "id": str(issue.id),
        "code": issue.code,
        "level": issue.level,
        "sheetName": issue.sheet_name,
        "rowNumber": issue.row_number,
        "columnName": issue.column_name,
        "message": issue.message,
        "changeId": str(issue.change_id) if issue.change_id else None,
        "acknowledged": issue.acknowledged_at is not None,
    }


def _money(value: Any) -> str | None:
    return None if value is None else format(value, "f")


async def review(db: AsyncSession, upload_id: uuid.UUID) -> dict[str, Any]:
    """What the review screen shows at the top: totals per account, change counts per sheet
    and how many issues of each level there are (PLAN.md §10.3)."""
    run = (await get_upload(db, upload_id)).upload.run_no
    batches = (
        await db.execute(
            select(UploadBatch, Account.label)
            .outerjoin(Account, Account.id == UploadBatch.account_id)
            .where(UploadBatch.upload_id == upload_id, UploadBatch.run_no == run)
            .order_by(UploadBatch.account_code, UploadBatch.as_of_date)
        )
    ).all()
    counts = (
        await db.execute(
            select(UploadChange.sheet_name, UploadChange.change_type, func.count())
            .where(UploadChange.upload_id == upload_id, UploadChange.run_no == run)
            .group_by(UploadChange.sheet_name, UploadChange.change_type)
            .order_by(UploadChange.sheet_name)  # the tabs keep their places
        )
    ).all()
    sheets: dict[str, dict[str, int]] = {}
    for sheet, kind, n in counts:
        sheets.setdefault(sheet, dict.fromkeys(CHANGE_TYPES, 0))[kind] = int(n)
    levels = dict.fromkeys(("error", "decision", "warning", "info"), 0)
    for level, n in (
        await db.execute(
            select(UploadIssue.level, func.count())
            .where(UploadIssue.upload_id == upload_id, UploadIssue.run_no == run)
            .group_by(UploadIssue.level)
        )
    ).all():
        levels[level] = int(n)
    return {
        "batches": [
            {
                "id": str(b.id),
                "accountCode": b.account_code,
                "accountLabel": label,
                "asOfDate": b.as_of_date.isoformat() if b.as_of_date else None,
                "rowsParsed": b.rows_parsed,
                "rowsMatched": b.rows_matched,
                "rowsFailed": b.rows_failed,
                "investedBefore": _money(b.invested_before),
                "investedAfter": _money(b.invested_after),
                "valueBefore": _money(b.value_before),
                "valueAfter": _money(b.value_after),
            }
            for b, label in batches
        ],
        "sheets": [{"sheetName": name, **_camel_counts(c)} for name, c in sheets.items()],
        "issueCounts": levels,
    }


def _camel_counts(counts: dict[str, int]) -> dict[str, int]:
    return {k: counts[k] for k in CHANGE_TYPES}


async def list_changes(
    db: AsyncSession,
    upload_id: uuid.UUID,
    *,
    sheet: str | None,
    change_type: str | None,
    page: int,
    page_size: int,
    change_id: uuid.UUID | None = None,
) -> tuple[list[dict[str, Any]], int]:
    run = (await get_upload(db, upload_id)).upload.run_no
    where = [UploadChange.upload_id == upload_id, UploadChange.run_no == run]
    if change_id is not None:
        where.append(UploadChange.id == change_id)
    if sheet:
        where.append(UploadChange.sheet_name == sheet)
    if change_type:
        if change_type not in CHANGE_TYPES:
            raise AppError(422, f"Unknown change type '{change_type}'.")
        where.append(UploadChange.change_type == change_type)
    total = (
        await db.execute(select(func.count()).select_from(UploadChange).where(*where))
    ).scalar_one()
    rows = (
        await db.execute(
            select(UploadChange, UploadBatch.account_code, UploadBatch.as_of_date, Instrument.name)
            .outerjoin(UploadBatch, UploadBatch.id == UploadChange.batch_id)
            .outerjoin(Instrument, Instrument.id == UploadChange.matched_instrument_id)
            .where(*where)
            .order_by(
                UploadChange.sheet_name,
                case((UploadChange.row_number.is_(None), 1), else_=0),
                UploadChange.row_number,
                UploadChange.id,
            )
            .limit(page_size)
            .offset((page - 1) * page_size)
        )
    ).all()
    return [change_view(*r) for r in rows], int(total)


def _decision_view(decision: dict[str, Any] | None) -> dict[str, Any] | None:
    if not decision:
        return None
    return {
        "action": decision.get("action"),
        "instrumentId": decision.get("instrumentId"),
        "applied": bool(decision.get("applied")),
    }


def change_view(
    change: UploadChange, account_code: str | None, as_of: Any, instrument_name: str | None
) -> dict[str, Any]:
    named = (change.new_values or change.old_values or {}).get("instrument_name")
    return {
        "id": str(change.id),
        "sheetName": change.sheet_name,
        "rowNumber": change.row_number,
        "accountCode": account_code,
        "asOfDate": as_of.isoformat() if as_of else None,
        "changeType": change.change_type,
        "instrumentName": instrument_name or named,
        "oldValues": change.old_values,
        "newValues": change.new_values,
        "changedFields": change.changed_fields or [],
        "matchedInstrumentId": str(change.matched_instrument_id)
        if change.matched_instrument_id
        else None,
        "matchMethod": change.match_method,
        "matchScore": _money(change.match_score),
        "candidates": change.candidates,
        "decision": _decision_view(change.decision),
        "entityType": change.entity_type,
        "naturalKey": change.natural_key,
        "applyMissing": change.apply_missing,
    }
