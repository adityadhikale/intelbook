"""Client reports (PLAN.md M10, §17.2 Reports, §20.7): asking for one, making it in the worker,
the archive and the download. All roles.

A request adds one row and one job per file. The worker gathers the figures, draws the file,
stores it and moves the row to `ready`. A report is never changed: making it again adds a row.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Text, cast, exists, func, or_, select, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.errors import AppError
from app.models.account import Account
from app.models.client import Client
from app.models.holdings import Snapshot
from app.models.job import Job
from app.models.report import Report
from app.models.user import User
from app.reports.content import SECTIONS, ReportError, chosen, day
from app.reports.content import Report as Content
from app.reports.pdf import render_pdf
from app.reports.xlsx import render_xlsx
from app.services import jobs, portfolio
from app.services.audit import AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.report_data import gather
from app.storage.file_store import FileStore, FileStoreError, FileStoreUnavailableError

logger = logging.getLogger("intelbook.reports")

BUCKET = "ib-reports"
LINK_SECONDS = 3600
MEDIA = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
RENDER = {"pdf": render_pdf, "xlsx": render_xlsx}
FAILED = "The report could not be made. Generate it again; tell an Admin if it keeps failing."


def _invalid(message: str, field: str) -> AppError:
    return AppError(400, message, [{"code": "INVALID", "field": field}])


def _event(
    ctx: RequestInfo, auth: AuthContext, kind: str, report: Report, after: dict[str, Any]
) -> AuditEvent:
    return AuditEvent(
        event_type=kind,
        entity_type="report",
        entity_id=report.id,
        client_id=report.client_id,
        user_id=auth.user.id,
        session_id=auth.session.id,
        after_state=after,
        ip_address=ctx.ip_address,
        user_agent=ctx.user_agent,
        request_id=ctx.request_id,
    )


def _facts(report: Report) -> dict[str, Any]:
    return {
        "reportDate": report.report_date.isoformat(),
        "format": report.format,
        "sections": list(report.sections),
    }


async def _client(db: AsyncSession, client_id: uuid.UUID) -> Client:
    client = (
        await db.execute(select(Client).where(Client.id == client_id, Client.is_deleted.is_(False)))
    ).scalar_one_or_none()
    if client is None:
        raise AppError(404, "Client not found.")
    return client


async def _latest_holdings(db: AsyncSession, client_id: uuid.UUID, by: date) -> date | None:
    """The newest as-of date of the client's holdings, on or before `by`."""
    return (
        await db.execute(
            select(func.max(Snapshot.as_of_date))
            .join(Account, Account.id == Snapshot.account_id)
            .where(
                Account.client_id == client_id,
                Account.is_deleted.is_(False),
                Snapshot.status == "current",
                Snapshot.is_deleted.is_(False),
                Snapshot.as_of_date <= by,
                # As in the valuation: an account closed by then holds nothing.
                or_(Account.closed_on.is_(None), Account.closed_on > by),
            )
        )
    ).scalar_one()


async def request(
    db: AsyncSession,
    ctx: RequestInfo,
    auth: AuthContext,
    client_id: uuid.UUID,
    *,
    report_date: date | None,
    sections: list[str] | None,
    formats: list[str],
) -> list[dict[str, Any]]:
    client = await _client(db, client_id)
    today = portfolio.today_ist()
    if report_date is not None and report_date > today:
        raise _invalid("The report date cannot be in the future.", "reportDate")
    if unknown := set(sections or []) - set(SECTIONS):
        raise _invalid(f"Unknown sections: {', '.join(sorted(unknown))}.", "sections")
    latest = await _latest_holdings(db, client_id, report_date or today)
    if latest is None:
        raise AppError(
            409,
            "This client has no holdings on or before that date, so there is nothing to report.",
            [{"code": "NO_HOLDINGS"}],
        )
    made: list[Report] = []
    for fmt in dict.fromkeys(formats):
        made.append(
            Report(
                id=uuid.uuid4(),
                client_id=client.id,
                report_date=report_date or latest,
                sections=chosen(sections),
                format=fmt,
                status="queued",
                generated_by=auth.user.id,
                created_by=auth.user.id,
            )
        )
    db.add_all(made)
    await db.flush()
    for report in made:
        # The rows and their jobs exist together or not at all.
        await jobs.enqueue(db, "generate_report", {"report_id": str(report.id)}, commit=False)
    for report in made:
        await write_audit(db, _event(ctx, auth, "CREATE", report, _facts(report)))
    await db.commit()
    return [await get(db, report.id) for report in made]


# --- the worker's half -----------------------------------------------------------------------


async def generate(
    factory: async_sessionmaker[AsyncSession], store: FileStore, report_id: uuid.UUID
) -> None:
    """Idempotent: a report that is already ready or failed is left alone."""
    async with factory() as db:
        report = (
            await db.execute(select(Report).where(Report.id == report_id).with_for_update())
        ).scalar_one_or_none()
        if report is None or report.status not in ("queued", "generating"):
            return
        report.status = "generating"
        await db.commit()
    try:
        async with factory() as db:
            name = (
                await db.execute(select(User.full_name).where(User.id == report.generated_by))
            ).scalar_one()
            content = await gather(
                db, report.client_id, report.report_date, list(report.sections), name
            )
        data = await asyncio.to_thread(RENDER[report.format], content)
        path = await _store(store, content, report, data)
        await _finish(factory, report_id, content, path, data)
    except (DBAPIError, FileStoreError, OSError):
        # The database or the file store was not there: the job is tried again. When it is out
        # of attempts, fail_abandoned() closes the report.
        raise
    except ReportError as exc:
        await _fail(factory, report_id, str(exc))
    except Exception:
        logger.exception("Report could not be made", extra={"report_id": str(report_id)})
        await _fail(factory, report_id, FAILED)


async def _store(store: FileStore, content: Content, report: Report, data: bytes) -> str:
    folder = f"{BUCKET}/{content.client_code}/{content.generated_on.year}"
    try:
        return await store.put(f"{folder}/{report.id}.{report.format}", data, MEDIA[report.format])
    except FileStoreUnavailableError:
        raise  # a second name would not help: the job is tried again
    except FileStoreError:
        # An earlier attempt stopped after storing its file. Files are never overwritten, so
        # this attempt's file gets a name of its own.
        name = f"{report.id}-{uuid.uuid4().hex[:8]}.{report.format}"
        return await store.put(f"{folder}/{name}", data, MEDIA[report.format])


async def _finish(
    factory: async_sessionmaker[AsyncSession],
    report_id: uuid.UUID,
    content: Content,
    path: str,
    data: bytes,
) -> None:
    async with factory() as db:
        report = (
            await db.execute(select(Report).where(Report.id == report_id).with_for_update())
        ).scalar_one()
        if report.status != "generating":
            return  # another run finished it meanwhile
        now = datetime.now(UTC)
        report.status = "ready"
        report.is_draft = content.is_draft
        report.storage_path, report.file_size = path, len(data)
        report.file_hash = hashlib.sha256(data).hexdigest()
        report.generated_at = report.updated_at = now
        await db.flush()
        await write_audit(
            db,
            AuditEvent(
                event_type="REPORT_GENERATED",
                entity_type="report",
                entity_id=report.id,
                client_id=report.client_id,
                user_id=report.generated_by,
                after_state={
                    **_facts(report),
                    "sha256": report.file_hash,
                    "size": len(data),
                    "draft": report.is_draft,
                },
            ),
        )
        await db.commit()


async def _fail(factory: async_sessionmaker[AsyncSession], report_id: uuid.UUID, why: str) -> None:
    async with factory() as db:
        report = (
            await db.execute(select(Report).where(Report.id == report_id).with_for_update())
        ).scalar_one()
        if report.status == "generating":
            report.status, report.failure_detail = "failed", why
            report.updated_at = datetime.now(UTC)
            await db.commit()


async def fail_abandoned(factory: async_sessionmaker[AsyncSession]) -> None:
    """Close the reports whose job has finally failed (the worker died, or the database or the
    file store stayed away), so nobody waits for them. The worker runs this now and then."""
    async with factory() as db:
        gone = exists().where(
            Job.job_type == "generate_report",
            Job.status == "failed",
            Job.payload["report_id"].astext == cast(Report.id, Text),
        )
        await db.execute(
            update(Report)
            .where(Report.status.in_(("queued", "generating")), gone)
            .values(status="failed", failure_detail=FAILED, updated_at=func.now())
            .execution_options(synchronize_session=False)
        )
        await db.commit()


# --- the archive -----------------------------------------------------------------------------


def _query() -> Any:
    return (
        select(Report, Client, User.full_name)
        .join(Client, Client.id == Report.client_id)
        .join(User, User.id == Report.generated_by)
        .where(Report.is_deleted.is_(False), Client.is_deleted.is_(False))
    )


def _view(report: Report, client: Client, who: str) -> dict[str, Any]:
    return {
        "id": str(report.id),
        "clientId": str(client.id),
        "clientName": client.name,
        "clientCode": client.client_code,
        "reportDate": report.report_date.isoformat(),
        "sections": list(report.sections),
        "format": report.format,
        "status": report.status,
        "isDraft": report.is_draft,
        "fileSize": report.file_size,
        "failureDetail": report.failure_detail,
        "generatedBy": who,
        "requestedAt": report.created_at.isoformat(),
        "generatedAt": report.generated_at.isoformat() if report.generated_at else None,
    }


async def _row(db: AsyncSession, report_id: uuid.UUID) -> tuple[Report, Client, str]:
    row = (await db.execute(_query().where(Report.id == report_id))).one_or_none()
    if row is None:
        raise AppError(404, "Report not found.")
    return row[0], row[1], row[2]


async def get(db: AsyncSession, report_id: uuid.UUID) -> dict[str, Any]:
    return _view(*await _row(db, report_id))


async def archive(
    db: AsyncSession,
    *,
    client_id: uuid.UUID | None = None,
    fmt: str | None = None,
    status: str | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
    page: int,
    page_size: int,
) -> tuple[list[dict[str, Any]], int]:
    """Newest first. The dates are the report dates."""
    if client_id is not None:
        await _client(db, client_id)
    query = _query()
    if client_id is not None:
        query = query.where(Report.client_id == client_id)
    if fmt is not None:
        query = query.where(Report.format == fmt)
    if status is not None:
        query = query.where(Report.status == status)
    if date_from is not None:
        query = query.where(Report.report_date >= date_from)
    if date_to is not None:
        query = query.where(Report.report_date <= date_to)
    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar_one()
    rows = await db.execute(
        query.order_by(Report.created_at.desc(), Report.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    return [_view(*row) for row in rows.all()], int(total)


def file_name(client: Client, report: Report) -> str:
    """The name the browser saves. It is part of the link, so it has no client name in it."""
    draft = "_DRAFT" if report.is_draft else ""
    return f"{client.client_code}_Portfolio_report_{day(report.report_date)}{draft}.{report.format}"


async def download(
    db: AsyncSession, store: FileStore, ctx: RequestInfo, auth: AuthContext, report_id: uuid.UUID
) -> dict[str, Any]:
    """A link to the file that works for 60 minutes. Asking for it is audited."""
    report, client, _ = await _row(db, report_id)
    if report.status != "ready" or report.storage_path is None:
        raise AppError(409, "The report is not ready.", [{"code": "NOT_READY"}])
    name = file_name(client, report)
    expires = datetime.now(UTC) + timedelta(seconds=LINK_SECONDS)
    try:
        url = await store.signed_url(report.storage_path, LINK_SECONDS, name)
    except FileStoreError:
        raise AppError(503, "The file could not be read. Try again shortly.") from None
    await write_audit(
        db,
        _event(ctx, auth, "REPORT_DOWNLOADED", report,
               {"format": report.format, "sha256": report.file_hash}),
    )  # fmt: skip
    await db.commit()
    return {"url": url, "filename": name, "expiresAt": expires.isoformat()}
