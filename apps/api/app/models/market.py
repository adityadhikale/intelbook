"""Prices, exchange rates, benchmarks and the record of each load (PLAN.md §13, §18.6).

Published figures, not business records: a price, rate or index value has no soft delete and no
audit row. Loading a day again replaces its figures; ib_market_data_runs says what was loaded,
when and by whom.
"""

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
    Index,
    Integer,
    Numeric,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

PRICE_SOURCES = ("nse", "bse", "amfi", "vendor")
RUN_SOURCES = ("nse", "bse", "amfi", "fbil", "benchmarks", "holidays")
RUN_STATUSES = ("running", "ok", "failed")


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


class Price(Base):
    __tablename__ = "ib_prices"
    __table_args__ = (
        CheckConstraint(_in("source", PRICE_SOURCES), name="source"),
        CheckConstraint("close > 0", name="close"),
        Index(
            "ix_ib_prices_fell",
            "instrument_id",
            "price_date",
            postgresql_where=text("fell_from IS NOT NULL"),
        ),
    )

    instrument_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ib_instruments.id"), primary_key=True
    )
    price_date: Mapped[date] = mapped_column(Date, primary_key=True)
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    close: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    # The day of the price before, when this one is more than 20% below it (same source).
    fell_from: Mapped[date | None] = mapped_column(Date)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FxRate(Base):
    """Rupees (the quote currency) for one unit of the base currency."""

    __tablename__ = "ib_fx_rates"
    __table_args__ = (
        CheckConstraint("rate > 0", name="rate"),
        CheckConstraint("base ~ '^[A-Z]{3}$' AND quote ~ '^[A-Z]{3}$'", name="currencies"),
        CheckConstraint("base <> quote", name="pair"),
    )

    rate_date: Mapped[date] = mapped_column(Date, primary_key=True)
    base: Mapped[str] = mapped_column(Text, primary_key=True)
    quote: Mapped[str] = mapped_column(Text, primary_key=True, server_default=text("'INR'"))
    source: Mapped[str] = mapped_column(Text, primary_key=True)
    rate: Mapped[Decimal] = mapped_column(Numeric(12, 6))


class Benchmark(StandardColumns, Base):
    __tablename__ = "ib_benchmarks"
    __table_args__ = (
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        Index(
            "uq_ib_benchmarks_name_live",
            "name",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = _id()
    name: Mapped[str] = mapped_column(Text)
    is_tri: Mapped[bool] = mapped_column(Boolean)
    currency: Mapped[str] = mapped_column(Text, server_default=text("'INR'"))
    source: Mapped[str | None] = mapped_column(Text)


class BenchmarkValue(Base):
    __tablename__ = "ib_benchmark_values"
    __table_args__ = (CheckConstraint("value > 0", name="value"),)

    benchmark_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("ib_benchmarks.id"), primary_key=True
    )
    value_date: Mapped[date] = mapped_column(Date, primary_key=True)
    value: Mapped[Decimal] = mapped_column(Numeric(20, 6))


class MarketDataRun(Base):
    __tablename__ = "ib_market_data_runs"
    __table_args__ = (
        CheckConstraint(_in("source", RUN_SOURCES), name="source"),
        CheckConstraint(_in("status", RUN_STATUSES), name="status"),
        Index("ix_ib_market_data_runs_started_at", "started_at"),
        Index("ix_ib_market_data_runs_source_for_date", "source", "for_date"),
    )

    id: Mapped[uuid.UUID] = _id()
    source: Mapped[str] = mapped_column(Text)
    # None: a file that holds many days (rates, benchmarks, holidays).
    for_date: Mapped[date | None] = mapped_column(Date)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(Text, server_default=text("'running'"))
    rows_loaded: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    # None: the schedule, or a file loaded on the server.
    started_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )


class MarketHoliday(Base):
    __tablename__ = "ib_market_holidays"

    holiday_date: Mapped[date] = mapped_column(Date, primary_key=True)
    exchange: Mapped[str] = mapped_column(Text, server_default=text("'NSE'"))
    description: Mapped[str | None] = mapped_column(Text)
