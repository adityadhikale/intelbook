"""ib_clients and ib_client_business_lines: the top of the Client → Holder → Account
hierarchy and the business lines a client is in (PLAN.md M2, §18.4)."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import CheckConstraint, Date, ForeignKey, Index, Integer, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

GEN_UUID = text("gen_random_uuid()")

CLIENT_TYPES = ("family", "individual", "corporate", "trust")
CLIENT_STATUSES = ("prospect", "active", "paused", "closed")
RISK_PROFILES = ("conservative", "moderate", "balanced", "growth", "aggressive")
# Client ID: "CCL-" and 6 digits (M2). Codes of soft-deleted clients stay reserved.
CLIENT_CODE_PATTERN = r"^CCL-[0-9]{6}$"

# Business lines and the category a client has in each (PLAN.md §0.3, M2). Outer PMS has none.
LINE_CATEGORIES: dict[str, tuple[str, ...]] = {
    "ria": ("individual", "non_individual"),
    "pms": ("individual", "non_individual", "nri"),
    "outer_pms": (),
}
LINE_CATEGORY_CHECK = (
    "(business_line = 'ria' AND category IN ('individual','non_individual'))"
    " OR (business_line = 'pms' AND category IN ('individual','non_individual','nri'))"
    " OR (business_line = 'outer_pms' AND category IS NULL)"
)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class Client(StandardColumns, Base):
    __tablename__ = "ib_clients"
    __table_args__ = (
        CheckConstraint(_in("client_type", CLIENT_TYPES), name="client_type"),
        CheckConstraint(_in("status", CLIENT_STATUSES), name="status"),
        CheckConstraint(_in("risk_profile", RISK_PROFILES), name="risk_profile"),
        CheckConstraint(f"client_code ~ '{CLIENT_CODE_PATTERN}'", name="client_code"),
        CheckConstraint("data_version >= 0", name="data_version"),
        Index(
            "ix_ib_clients_name_live",
            "name",
            postgresql_where=text("is_deleted = false"),
        ),
        Index("ix_ib_clients_relationship_manager_id", "relationship_manager_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=GEN_UUID,
    )
    client_code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    client_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    onboarding_date: Mapped[date | None] = mapped_column(Date)
    relationship_manager_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    risk_profile: Mapped[str | None] = mapped_column(Text)
    # References ib_benchmarks, which arrives in Phase 2; its foreign key is added then.
    default_benchmark_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    notes: Mapped[str | None] = mapped_column(Text)
    # `metadata` is reserved on SQLAlchemy models, so the attribute has another name.
    extra_metadata: Mapped[dict[str, Any] | None] = mapped_column("metadata", JSONB)


class ClientBusinessLine(StandardColumns, Base):
    __tablename__ = "ib_client_business_lines"
    __table_args__ = (
        CheckConstraint(_in("business_line", tuple(LINE_CATEGORIES)), name="business_line"),
        CheckConstraint(LINE_CATEGORY_CHECK, name="category"),
        Index(
            "ix_ib_client_business_lines_client_id_business_line",
            "client_id",
            "business_line",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=GEN_UUID,
    )
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_clients.id"))
    business_line: Mapped[str] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(Text)
