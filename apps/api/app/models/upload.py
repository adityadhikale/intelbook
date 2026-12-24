"""ib_uploads, ib_upload_issues, ib_upload_batches and ib_upload_changes (PLAN.md M4, §10, §18.9).

An upload is never deleted: it moves through its states and keeps its issues. The original file
is in the file store (path and SHA-256 here).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import CHAR

from app.db.base import Base

UPLOAD_STATUSES = (
    "uploaded", "processing", "review_required", "committing", "committed", "discarded", "failed",
)  # fmt: skip
ISSUE_LEVELS = ("error", "warning", "decision", "info")
CHANGE_TYPES = ("added", "updated", "unchanged", "removed", "missing")
MATCH_METHODS = ("isin", "code", "alias", "fuzzy", "manual", "created")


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
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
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
    run_no: Mapped[int] = mapped_column(Integer, server_default=text("1"))  # the current pass


class UploadIssue(Base):
    __tablename__ = "ib_upload_issues"
    __table_args__ = (
        CheckConstraint(f"level IN ({_in(ISSUE_LEVELS)})", name="level"),
        Index("ix_ib_upload_issues_upload_id", "upload_id"),
        Index("ix_ib_upload_issues_upload_id_run_no", "upload_id", "run_no"),
        Index("ix_ib_upload_issues_change_id", "change_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_uploads.id"))
    code: Mapped[str] = mapped_column(Text)
    level: Mapped[str] = mapped_column(Text)
    sheet_name: Mapped[str | None] = mapped_column(Text)
    row_number: Mapped[int | None] = mapped_column(Integer)
    column_name: Mapped[str | None] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    run_no: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    change_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_upload_changes.id")
    )
    acknowledged_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UploadBatch(Base):
    """One account on one as-of date, with its before and after totals."""

    __tablename__ = "ib_upload_batches"
    __table_args__ = (
        Index("ix_ib_upload_batches_upload_id", "upload_id"),
        Index("ix_ib_upload_batches_upload_id_run_no", "upload_id", "run_no"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_uploads.id"))
    sheet_name: Mapped[str] = mapped_column(Text)
    account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_accounts.id")
    )
    run_no: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    account_code: Mapped[str | None] = mapped_column(Text)  # as the file names it
    as_of_date: Mapped[date | None] = mapped_column(Date)
    rows_parsed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    rows_matched: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    rows_failed: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    invested_before: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    invested_after: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    value_before: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    value_after: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))


class UploadChange(Base):
    """A staged change. Nothing reaches a business table before commit."""

    __tablename__ = "ib_upload_changes"
    __table_args__ = (
        CheckConstraint(f"change_type IN ({_in(CHANGE_TYPES)})", name="change_type"),
        CheckConstraint(
            f"match_method IS NULL OR match_method IN ({_in(MATCH_METHODS)})", name="match_method"
        ),
        Index("ix_ib_upload_changes_upload_id", "upload_id"),
        Index("ix_ib_upload_changes_upload_id_run_no", "upload_id", "run_no"),
        Index("ix_ib_upload_changes_batch_id", "batch_id"),
        Index(
            "ix_ib_upload_changes_upload_id_sheet_name_change_type",
            "upload_id",
            "sheet_name",
            "change_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_uploads.id"))
    batch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_upload_batches.id")
    )
    run_no: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    sheet_name: Mapped[str] = mapped_column(Text)
    row_number: Mapped[int | None] = mapped_column(Integer)
    entity_type: Mapped[str] = mapped_column(Text)
    natural_key: Mapped[str | None] = mapped_column(Text)
    target_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    change_type: Mapped[str] = mapped_column(Text)
    old_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    new_values: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    changed_fields: Mapped[list[str] | None] = mapped_column(ARRAY(Text))
    matched_instrument_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_instruments.id")
    )
    match_method: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    candidates: Mapped[list[Any] | None] = mapped_column(JSONB)
    decision: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    apply_missing: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
