"""Holdings: snapshots and their lines, PMS statement summaries, cash flows (PLAN.md §18.5).

A snapshot is one account on one as-of date at one version; a commit supersedes the previous
version rather than overwriting it. These tables are written by the commit (week 5); the
change-set builder reads them to say what a new file adds, updates or removes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import CHAR

from app.db.base import Base
from app.models.standard import StandardColumns

SNAPSHOT_STATUSES = ("current", "superseded", "rolled_back")
SNAPSHOT_SOURCES = ("template", "portal", "migration", "statement")
MATCH_METHODS = ("isin", "code", "alias", "fuzzy", "manual", "created")
FLOW_TYPES = ("deposit", "withdrawal", "fee", "dividend", "distribution", "interest", "tax")
FLOW_SOURCES = ("template", "portal", "transaction")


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


class Snapshot(StandardColumns, Base):
    __tablename__ = "ib_snapshots"
    __table_args__ = (
        CheckConstraint(_in("status", SNAPSHOT_STATUSES), name="status"),
        CheckConstraint(_in("source", SNAPSHOT_SOURCES), name="source"),
        CheckConstraint("version_num >= 1", name="version_num"),
        UniqueConstraint(
            "account_id",
            "as_of_date",
            "version_num",
            name="uq_ib_snapshots_account_id_as_of_date_version_num",
        ),
        # One current snapshot per account and date.
        Index(
            "uq_ib_snapshots_current",
            "account_id",
            "as_of_date",
            unique=True,
            postgresql_where=text("status = 'current'"),
        ),
        Index("ix_ib_snapshots_upload_id", "upload_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    account_id: Mapped[uuid.UUID] = _fk("ib_accounts")
    as_of_date: Mapped[date] = mapped_column(Date)
    version_num: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(Text)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)
    supersedes_id: Mapped[uuid.UUID | None] = _fk("ib_snapshots", nullable=True)
    edit_reason: Mapped[str | None] = mapped_column(Text)
    invested_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    market_value_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    line_count: Mapped[int | None] = mapped_column(Integer)
    committed_by: Mapped[uuid.UUID | None] = _fk("ib_users", nullable=True)
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class HoldingLine(StandardColumns, Base):
    __tablename__ = "ib_holding_lines"
    __table_args__ = (
        CheckConstraint(
            "match_method IS NULL OR " + _in("match_method", MATCH_METHODS), name="match_method"
        ),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("fx_rate > 0", name="fx_rate"),
        Index("ix_ib_holding_lines_snapshot_id", "snapshot_id"),
        Index("ix_ib_holding_lines_instrument_id", "instrument_id"),
    )

    id: Mapped[uuid.UUID] = _id()
    snapshot_id: Mapped[uuid.UUID] = _fk("ib_snapshots")
    instrument_id: Mapped[uuid.UUID] = _fk("ib_instruments")
    raw_name: Mapped[str | None] = mapped_column(Text)
    raw_identifier: Mapped[str | None] = mapped_column(Text)
    source_sheet: Mapped[str | None] = mapped_column(Text)
    source_row: Mapped[int | None] = mapped_column(Integer)
    match_method: Mapped[str | None] = mapped_column(Text)
    match_score: Mapped[Decimal | None] = mapped_column(Numeric(5, 2))
    quantity: Mapped[Decimal] = mapped_column(Numeric(24, 8))
    avg_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    currency: Mapped[str] = mapped_column(CHAR(3))
    fx_rate: Mapped[Decimal] = mapped_column(Numeric(12, 6), server_default=text("1"))
    invested_native: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    price_native: Mapped[Decimal | None] = mapped_column(Numeric(20, 8))
    market_value_native: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    invested_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    market_value_inr: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    unrealised_pnl_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    realised_pnl_reported: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    xirr_reported: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    is_advised: Mapped[bool] = mapped_column(Boolean)
    source_text: Mapped[str | None] = mapped_column(Text)
    notes: Mapped[str | None] = mapped_column(Text)
    extra: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class PmsStatementSummary(StandardColumns, Base):
    __tablename__ = "ib_pms_statement_summaries"
    __table_args__ = (
        Index(
            "uq_ib_pms_statement_summaries_account_id_as_of_date",
            "account_id",
            "as_of_date",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    account_id: Mapped[uuid.UUID] = _fk("ib_accounts")
    as_of_date: Mapped[date] = mapped_column(Date)
    product_id: Mapped[uuid.UUID | None] = _fk("ib_products", nullable=True)
    equity_cost: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    equity_value: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    cash_balance: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    payables: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    total_value: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    realised_gain_reported: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    income_reported: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    return_reported: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    return_period_text: Mapped[str | None] = mapped_column(Text)
    source_text: Mapped[str | None] = mapped_column(Text)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)


class CashFlow(StandardColumns, Base):
    __tablename__ = "ib_cash_flows"
    __table_args__ = (
        CheckConstraint(_in("flow_type", FLOW_TYPES), name="flow_type"),
        CheckConstraint(_in("source", FLOW_SOURCES), name="source"),
        CheckConstraint("amount > 0", name="amount"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="fx_rate"),
        Index(
            "ix_ib_cash_flows_account_id_flow_date",
            "account_id",
            "flow_date",
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    account_id: Mapped[uuid.UUID] = _fk("ib_accounts")
    flow_date: Mapped[date] = mapped_column(Date)
    flow_type: Mapped[str] = mapped_column(Text)
    amount: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    currency: Mapped[str] = mapped_column(CHAR(3), server_default=text("'INR'"))
    fx_rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    amount_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    is_external: Mapped[bool] = mapped_column(Boolean)
    source: Mapped[str] = mapped_column(Text)
    upload_id: Mapped[uuid.UUID | None] = _fk("ib_uploads", nullable=True)
    notes: Mapped[str | None] = mapped_column(Text)
