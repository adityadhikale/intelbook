"""ib_template_versions: the Excel template specs in use (PLAN.md §9.7, §18.3)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class TemplateVersion(Base):
    __tablename__ = "ib_template_versions"
    __table_args__ = (
        CheckConstraint(r"version_code ~ '^IB-T[1-9][0-9]*\.[0-9]+$'", name="version_code"),
        CheckConstraint("accepted_for_upload OR NOT is_current", name="current_accepted"),
        Index(
            "uq_ib_template_versions_current",
            "is_current",
            unique=True,
            postgresql_where=text("is_current"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    version_code: Mapped[str] = mapped_column(Text, unique=True)
    sheet_definitions: Mapped[dict[str, Any]] = mapped_column(JSONB)
    spec_checksum: Mapped[str] = mapped_column(Text)
    is_current: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    accepted_for_upload: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Empty for a version that came with a release of IntelBook.
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
