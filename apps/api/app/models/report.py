"""ib_reports: the archive of client reports (PLAN.md M10, §18.9). One row per file; a report is
never changed or overwritten, making it again adds a row."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CHAR,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

FORMATS = ("pdf", "xlsx")
STATUSES = ("queued", "generating", "ready", "failed")


class Report(StandardColumns, Base):
    __tablename__ = "ib_reports"
    __table_args__ = (
        CheckConstraint("format IN ('pdf','xlsx')", name="format"),
        CheckConstraint("status IN ('queued','generating','ready','failed')", name="status"),
        CheckConstraint(
            "status <> 'ready' OR (storage_path IS NOT NULL AND file_hash IS NOT NULL "
            "AND generated_at IS NOT NULL)",
            name="ready_has_file",
        ),
        Index("ix_ib_reports_client_id_created_at", "client_id", "created_at"),
        Index("ix_ib_reports_created_at", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_clients.id"))
    report_date: Mapped[date] = mapped_column(Date)
    sections: Mapped[list[Any]] = mapped_column(JSONB)
    format: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'queued'"))
    # True while the disclaimer text has no compliance approval: every page says so.
    is_draft: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    storage_path: Mapped[str | None] = mapped_column(Text)
    file_hash: Mapped[str | None] = mapped_column(CHAR(64))
    file_size: Mapped[int | None] = mapped_column(Integer)
    failure_detail: Mapped[str | None] = mapped_column(Text)
    generated_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_users.id"))
    generated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
