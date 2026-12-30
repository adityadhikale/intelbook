"""Calculated tables (PLAN.md §12.5, §18.9): worked out again from holdings, prices and cash flows
at any time, so rows are replaced and deleted without an audit row."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    Text,
    false,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class DailyValue(Base):
    """What an account was worth at the end of a day. An invested amount is None when a holding
    has no cost, the flow when one of the day has no amount in rupees."""

    __tablename__ = "ib_valuation_daily"

    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ib_accounts.id"), primary_key=True)
    val_date: Mapped[date] = mapped_column(Date, primary_key=True)
    market_value_inr: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    invested_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    advised_value_inr: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    advised_invested_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    net_flow_inr: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    priced_value_inr: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    entered_value_inr: Mapped[Decimal] = mapped_column(Numeric(20, 4))
    stale_price_count: Mapped[int] = mapped_column(Integer)


class PerformanceCache(Base):
    __tablename__ = "ib_performance_cache"
    __table_args__ = (
        CheckConstraint("basis IN ('gross','net')", name="basis"),
        CheckConstraint(
            "data_quality IN ('exact','estimated','insufficient')", name="data_quality"
        ),
    )

    entity_type: Mapped[str] = mapped_column(Text, primary_key=True)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    period_code: Mapped[str] = mapped_column(Text, primary_key=True)
    as_of_date: Mapped[date] = mapped_column(Date, primary_key=True)
    method: Mapped[str] = mapped_column(Text, primary_key=True)
    basis: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    xirr: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    benchmark_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 8))
    data_quality: Mapped[str] = mapped_column(Text)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    start_date: Mapped[date | None] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    partial: Mapped[bool] = mapped_column(Boolean, server_default=false())
    large_flow: Mapped[bool] = mapped_column(Boolean, server_default=false())
    guessed_flows: Mapped[bool] = mapped_column(Boolean, server_default=false())
