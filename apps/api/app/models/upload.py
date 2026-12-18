"""ib_uploads and ib_upload_issues (PLAN.md M4, §10, §18.9).

An upload is never deleted: it moves through its states and keeps its issues. The original file
is in the file store (path and SHA-256 here).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import CHAR

from app.db.base import Base

UPLOAD_STATUSES = (
    "uploaded", "processing", "review_required", "committing", "committed", "discarded", "failed",
)  # fmt: skip
ISSUE_LEVELS = ("error", "warning", "decision", "info")


def _in(values: tuple[str, ...]) -> str:
    return ",".join(repr(v) for v in values)


def _count() -> Mapped[int]:
    return mapped_column(Integer, server_default=text("0"))


class Upload(Base):
    __tablename__ = "ib_uploads"
    __table_args__ = (
        CheckConstraint(f"status IN ({_in(UPLOAD_STATUSES)})", name="status"),
        CheckConstraint("file_hash ~ '^[0-9a-f]{64}$'", name="file_hash"),
        CheckConstraint("file_size >= 0", name="file_size"),
        Index("ix_ib_uploads_client_id_uploaded_at", "client_id", "uploaded_at"),
        Index("ix_ib_uploads_file_hash", "file_hash"),
        Index("ix_ib_uploads_status", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    client_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_clients.id")
    )
    uploaded_by: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    original_filename: Mapped[str | None] = mapped_column(Text)
    storage_path: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_hash: Mapped[str] = mapped_column(CHAR(64))
    template_version: Mapped[str | None] = mapped_column(Text)
    file_data_version: Mapped[int | None] = mapped_column(Integer)
    processed_against_version: Mapped[int | None] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text, server_default=text("'uploaded'"))
    stale_override_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    stale_override_reason: Mapped[str | None] = mapped_column(Text)
    row_count: Mapped[int] = _count()
    added_count: Mapped[int] = _count()
    updated_count: Mapped[int] = _count()
    removed_count: Mapped[int] = _count()
    missing_count: Mapped[int] = _count()
    error_count: Mapped[int] = _count()
    warning_count: Mapped[int] = _count()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    discarded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    committed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    discarded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    discard_reason: Mapped[str | None] = mapped_column(Text)
    failure_detail: Mapped[str | None] = mapped_column(Text)
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class UploadIssue(Base):
    __tablename__ = "ib_upload_issues"
    __table_args__ = (
        CheckConstraint(f"level IN ({_in(ISSUE_LEVELS)})", name="level"),
        Index("ix_ib_upload_issues_upload_id", "upload_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, server_default=text("gen_random_uuid()")
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_uploads.id"))
    code: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    sheet_name: Mapped[str | None] = mapped_column(Text)
    row_number: Mapped[int | None] = mapped_column(Integer)
    column_name: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
