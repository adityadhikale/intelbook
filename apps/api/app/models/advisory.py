"""Advisory content: review notes, action items, allocation plans, data requests and
reconciliation notes (PLAN.md §18.8). Written by the upload commit (week 6)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

PRIORITIES = ("high", "medium", "low")
REVIEW_STATUSES = ("open", "discussed", "actioned", "closed")
ACTION_STATUSES = ("not_started", "in_progress", "done", "dropped")
REQUEST_STATUSES = ("open", "pending_client", "received", "closed")
PLAN_STATUSES = ("draft", "active", "superseded")
LINE_STATUSES = ("planned", "in_progress", "deployed", "dropped")
LINE_TYPES = ("new_money", "switch", "rebalance", "hold")
VIEWS = ("buy", "accumulate", "hold", "reduce", "sell", "watch", "avoid")
LIVE = text("is_deleted = false")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


def _id() -> Mapped[uuid.UUID]:
    return mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )


def _fk(target: str, *, nullable: bool = False) -> Any:
    return mapped_column(UUID(as_uuid=True), ForeignKey(f"{target}.id"), nullable=nullable)


class ReviewNote(StandardColumns, Base):
    __tablename__ = "ib_review_notes"
    __table_args__ = (
        CheckConstraint(f"priority IS NULL OR {_in('priority', PRIORITIES)}", name="priority"),
        CheckConstraint(_in("status", REVIEW_STATUSES), name="status"),
        Index("ix_ib_review_notes_client_id", "client_id", postgresql_where=LIVE),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    theme: Mapped[str] = mapped_column(Text)
    scope: Mapped[str | None] = mapped_column(Text)
    observation: Mapped[str | None] = mapped_column(Text)
    direction: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[str | None] = mapped_column(Text)
    meeting_date: Mapped[date | None] = mapped_column(Date)
    next_review_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    attachments: Mapped[Any | None] = mapped_column(JSONB)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class ActionItem(StandardColumns, Base):
    __tablename__ = "ib_action_items"
    __table_args__ = (
        CheckConstraint(f"priority IS NULL OR {_in('priority', PRIORITIES)}", name="priority"),
        CheckConstraint(_in("status", ACTION_STATUSES), name="status"),
        Index("ix_ib_action_items_client_id", "client_id", postgresql_where=LIVE),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    review_note_id: Mapped[uuid.UUID | None] = _fk("ib_review_notes", nullable=True)
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str | None] = mapped_column(Text)
    owner_user_id: Mapped[uuid.UUID | None] = _fk("ib_users", nullable=True)
    owner_text: Mapped[str | None] = mapped_column(Text)
    timing: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    priority: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'not_started'"))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class AllocationPlan(StandardColumns, Base):
    __tablename__ = "ib_allocation_plans"
    __table_args__ = (
        CheckConstraint(_in("status", PLAN_STATUSES), name="status"),
        CheckConstraint("version_num >= 1", name="version_num"),
        UniqueConstraint(
            "client_id",
            "plan_name",
            "plan_date",
            "version_num",
            name="uq_ib_allocation_plans_version",
        ),
        Index(
            "uq_ib_allocation_plans_live",
            "client_id",
            "plan_name",
            "plan_date",
            unique=True,
            postgresql_where=text("is_deleted = false AND status <> 'superseded'"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    plan_name: Mapped[str] = mapped_column(Text)
    plan_date: Mapped[date] = mapped_column(Date)
    version_num: Mapped[int] = mapped_column(Integer, server_default=text("1"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    notes: Mapped[str | None] = mapped_column(Text)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class AllocationPlanLine(StandardColumns, Base):
    __tablename__ = "ib_allocation_plan_lines"
    __table_args__ = (
        CheckConstraint("(product_id IS NULL) <> (asset_class IS NULL)", name="target"),
        CheckConstraint(f"line_type IS NULL OR {_in('line_type', LINE_TYPES)}", name="line_type"),
        CheckConstraint(_in("status", LINE_STATUSES), name="status"),
        CheckConstraint(
            "target_amount_inr IS NOT NULL OR target_pct IS NOT NULL", name="amount_or_pct"
        ),
        Index("ix_ib_allocation_plan_lines_plan_id", "plan_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    plan_id: Mapped[uuid.UUID] = _fk("ib_allocation_plans")
    product_id: Mapped[uuid.UUID | None] = _fk("ib_products", nullable=True)
    asset_class: Mapped[str | None] = mapped_column(Text)
    holder_id: Mapped[uuid.UUID | None] = _fk("ib_holders", nullable=True)
    account_id: Mapped[uuid.UUID | None] = _fk("ib_accounts", nullable=True)
    target_amount_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    target_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    expected_return_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    line_type: Mapped[str | None] = mapped_column(Text)
    deployment_timeline: Mapped[str | None] = mapped_column(Text)
    deploy_by_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, server_default=text("'planned'"))
    notes: Mapped[str | None] = mapped_column(Text)


class DataRequest(StandardColumns, Base):
    __tablename__ = "ib_data_requests"
    __table_args__ = (
        CheckConstraint(_in("status", REQUEST_STATUSES), name="status"),
        Index("ix_ib_data_requests_client_id", "client_id", postgresql_where=LIVE),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    item: Mapped[str] = mapped_column(Text)
    requested_on: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(Text, server_default=text("'open'"))
    resolved_on: Mapped[date | None] = mapped_column(Date)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class ReconciliationNote(StandardColumns, Base):
    """Internal only: never in a report, hidden from Viewers."""

    __tablename__ = "ib_reconciliation_notes"
    __table_args__ = (
        Index("ix_ib_reconciliation_notes_client_id", "client_id", postgresql_where=LIVE),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    account_id: Mapped[uuid.UUID | None] = _fk("ib_accounts", nullable=True)
    topic: Mapped[str] = mapped_column(Text)
    related_sheet: Mapped[str | None] = mapped_column(Text)
    discrepancy_type: Mapped[str | None] = mapped_column(Text)
    note: Mapped[str] = mapped_column(Text)
    resolution: Mapped[str | None] = mapped_column(Text)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class ClientView(StandardColumns, Base):
    """CREST's view on an instrument for one client. A change makes a new row and the old one
    points to it in `superseded_by`; the current view is the live row that nothing supersedes."""

    __tablename__ = "ib_client_views"
    __table_args__ = (
        CheckConstraint(_in("view", VIEWS), name="view"),
        CheckConstraint("superseded_by IS DISTINCT FROM id", name="superseded_self"),
        Index(
            "uq_ib_client_views_current",
            "client_id",
            "instrument_id",
            unique=True,
            postgresql_where=text("is_deleted = false AND superseded_by IS NULL"),
        ),
        Index("ix_ib_client_views_client_id", "client_id", postgresql_where=LIVE),
    )

    id: Mapped[uuid.UUID] = _id()
    client_id: Mapped[uuid.UUID] = _fk("ib_clients")
    instrument_id: Mapped[uuid.UUID] = _fk("ib_instruments")
    view: Mapped[str] = mapped_column(Text)
    rationale: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[date] = mapped_column(Date)
    # Deferred: a view is marked superseded just before its replacement is inserted.
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ib_client_views.id", deferrable=True, initially="DEFERRED"),
    )
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class FirmView(StandardColumns, Base):
    """CREST's view on an instrument for every client, until a client view replaces it for one.
    It keeps its history as a client view does."""

    __tablename__ = "ib_firm_views"
    __table_args__ = (
        CheckConstraint(_in("view", VIEWS), name="view"),
        CheckConstraint(_in("conviction", PRIORITIES), name="conviction"),
        CheckConstraint("target_price > 0", name="target_price"),
        CheckConstraint("expires_on >= effective_from", name="expires_on"),
        CheckConstraint("superseded_by IS DISTINCT FROM id", name="superseded_self"),
        Index(
            "uq_ib_firm_views_current",
            "instrument_id",
            unique=True,
            postgresql_where=text("is_deleted = false AND superseded_by IS NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    instrument_id: Mapped[uuid.UUID] = _fk("ib_instruments")
    view: Mapped[str] = mapped_column(Text)
    conviction: Mapped[str | None] = mapped_column(Text)
    target_price: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    rationale: Mapped[str | None] = mapped_column(Text)
    tags: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    effective_from: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date | None] = mapped_column(Date)  # the last day it holds
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("ib_firm_views.id", deferrable=True, initially="DEFERRED"),
    )
