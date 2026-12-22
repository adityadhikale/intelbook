"""Admin → Audit log: search and CSV export (PLAN.md M11, §17.2, §23.2). Read only, except
that an export writes its own AUDIT_EXPORT row before any data leaves."""

from __future__ import annotations

import csv
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from io import StringIO
from typing import Any

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.audit import AuditLog
from app.models.client import Client
from app.models.user import User
from app.services.audit import EVENT_TYPES, AuditEvent, write_audit
from app.services.auth import AuthContext, RequestInfo
from app.services.clients import IST

MAX_EXPORT_ROWS = 50_000
BATCH = 2_000
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
CSV_HEADERS = (
    "Event ID", "Time (IST)", "Event", "User", "User ID", "Record type", "Record ID",
    "Client ID", "Reason", "Before", "After", "IP address", "Browser", "Request ID",
    "Session ID", "Upload ID",
)  # fmt: skip


@dataclass(frozen=True)
class AuditFilter:
    user_id: uuid.UUID | None = None
    event_type: str | None = None
    entity_type: str | None = None
    entity_id: uuid.UUID | None = None
    client_code: str | None = None
    date_from: date | None = None  # days in India, both included
    date_to: date | None = None

    def conditions(self) -> list[ColumnElement[bool]]:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            detail = "The start date is after the end date."
            raise AppError(422, detail, [{"code": "INVALID", "field": "date_from",
                                          "detail": detail}])  # fmt: skip
        found: list[ColumnElement[bool]] = []
        if self.user_id:
            found.append(AuditLog.user_id == self.user_id)
        if self.event_type:
            found.append(AuditLog.event_type == self.event_type)
        if self.entity_type:
            found.append(AuditLog.entity_type == self.entity_type)
        if self.entity_id:
            found.append(AuditLog.entity_id == self.entity_id)
        if self.client_code:
            # Deleted clients too: their history is still searched by Client ID.
            code = self.client_code.strip().upper()
            found.append(
                AuditLog.client_id
                == select(Client.id).where(Client.client_code == code).scalar_subquery()
            )
        if self.date_from:
            found.append(AuditLog.event_time >= datetime.combine(self.date_from, time(), IST))
        if self.date_to:
            end = datetime.combine(self.date_to + timedelta(days=1), time(), IST)
            found.append(AuditLog.event_time < end)
        return found

    def summary(self) -> dict[str, Any]:
        return {k: v for k, v in vars(self).items() if v is not None}


def _rows(conditions: list[ColumnElement[bool]]) -> Any:
    # Outer joins: a permanently deleted user, or a system event, still has its row.
    return (
        select(AuditLog, User.full_name, Client.client_code)
        .outerjoin(User, User.id == AuditLog.user_id)
        .outerjoin(Client, Client.id == AuditLog.client_id)
        .where(*conditions)
    )


def _text(value: Any) -> str | None:
    return None if value is None else str(value)


def _view(row: AuditLog, user_name: str | None, client_code: str | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "eventTime": row.event_time.isoformat(),
        "eventType": row.event_type,
        "entityType": row.entity_type,
        "entityId": _text(row.entity_id),
        "userId": _text(row.user_id),
        "userName": user_name,
        "clientId": _text(row.client_id),
        "clientCode": client_code,
        "batchId": _text(row.batch_id),
        "reason": row.reason,
        "before": row.before_state,
        "after": row.after_state,
        "ipAddress": _text(row.ip_address),
        "userAgent": row.user_agent,
        "requestId": row.request_id,
        "sessionId": _text(row.session_id),
    }


async def search(
    db: AsyncSession, where: AuditFilter, *, page: int, page_size: int
) -> tuple[list[dict[str, Any]], int]:
    conditions = where.conditions()
    total = (
        await db.execute(select(func.count()).select_from(AuditLog).where(*conditions))
    ).scalar_one()
    rows = await db.execute(
        _rows(conditions)
        .order_by(AuditLog.id.desc())
        .limit(page_size)
        .offset((page - 1) * page_size)
    )
    return [_view(*row) for row in rows], total


async def options(db: AsyncSession) -> dict[str, list[str]]:
    """The choices for the filters: every known event, and the record types in the log."""
    kinds = await db.execute(select(AuditLog.entity_type).distinct())
    return {"eventTypes": sorted(EVENT_TYPES), "entityTypes": sorted(kinds.scalars())}


def _cell(value: Any) -> str:
    """Text for a spreadsheet: never read as a formula (§22.8)."""
    if value is None:
        return ""
    if isinstance(value, Mapping | list):
        value = json.dumps(value, ensure_ascii=False, sort_keys=True)
    text = str(value)
    return f"'{text}" if text.startswith(FORMULA_START) else text


async def export_csv(
    db: AsyncSession, ctx: RequestInfo, auth: AuthContext, where: AuditFilter
) -> bytes:
    conditions = where.conditions()
    # The newest row now: the export's own row, and anything after it, stays out.
    count, last = (
        await db.execute(select(func.count(), func.max(AuditLog.id)).where(*conditions))
    ).one()
    if count > MAX_EXPORT_ROWS:
        raise AppError(
            400,
            f"This export has {count:,} rows; the most is {MAX_EXPORT_ROWS:,}. "
            "Narrow the dates or filters.",
            [{"code": "EXPORT_TOO_LARGE"}],
        )
    await write_audit(
        db,
        AuditEvent(
            event_type="AUDIT_EXPORT",
            entity_type="audit_log",
            user_id=auth.user.id,
            session_id=auth.session.id,
            after_state={"filters": where.summary(), "rows": count},
            ip_address=ctx.ip_address,
            user_agent=ctx.user_agent,
            request_id=ctx.request_id,
        ),
    )
    await db.commit()

    out = StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(CSV_HEADERS)
    before = (last or 0) + 1
    while True:
        batch = (
            await db.execute(
                _rows([*conditions, AuditLog.id < before]).order_by(AuditLog.id.desc()).limit(BATCH)
            )
        ).all()
        for row, user_name, client_code in batch:
            writer.writerow([_cell(v) for v in (
                row.id, row.event_time.astimezone(IST).isoformat(sep=" ", timespec="seconds"),
                row.event_type, user_name, row.user_id, row.entity_type, row.entity_id,
                client_code, row.reason, row.before_state, row.after_state, row.ip_address,
                row.user_agent, row.request_id, row.session_id, row.batch_id,
            )])  # fmt: skip
        if len(batch) < BATCH:
            break
        before = batch[-1][0].id
        db.expunge_all()  # keep memory to one batch of rows
    return out.getvalue().encode("utf-8-sig")  # the mark lets Excel read ₹ and names correctly
