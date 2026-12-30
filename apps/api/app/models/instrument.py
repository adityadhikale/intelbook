"""The instrument master and its aliases (PLAN.md M6, §18.6).

An instrument is one security: a share, fund scheme, ETF, bond, offshore fund and so on. The
ISIN is the primary identifier where one exists. Aliases hold spelling variants and learned
matches so an uploaded name finds its instrument again.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, Numeric, Text, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

ASSET_CLASSES = (
    "equity", "unlisted_equity", "mutual_fund", "etf", "reit", "invit", "us_equity",
    "offshore_fund", "aif", "bond", "fd", "nps", "cash", "payable", "structured", "other",
)  # fmt: skip
INSTRUMENT_STATUSES = ("active", "unverified", "delisted", "merged")
SOURCES = ("nse", "bse", "amfi", "vendor", "manual", "upload")
ALIAS_TYPES = ("name", "symbol", "scheme_code", "old_name", "ticker")
PLANS = ("direct", "regular")
OPTIONS = ("growth", "idcw")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class Instrument(StandardColumns, Base):
    __tablename__ = "ib_instruments"
    __table_args__ = (
        CheckConstraint(_in("asset_class", ASSET_CLASSES), name="asset_class"),
        CheckConstraint(_in("status", INSTRUMENT_STATUSES), name="status"),
        CheckConstraint(_in("source", SOURCES), name="source"),
        CheckConstraint(_in("plan", PLANS), name="plan"),
        CheckConstraint("\"option\" IN ('growth','idcw')", name="option"),
        CheckConstraint("isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'", name="isin"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("country ~ '^[A-Z]{2}$'", name="country"),
        CheckConstraint("(status = 'merged') = (merged_into_id IS NOT NULL)", name="merged"),
        CheckConstraint("merged_into_id IS DISTINCT FROM id", name="merged_self"),
        CheckConstraint("expense_ratio >= 0", name="expense_ratio"),
        CheckConstraint("data_version >= 0", name="data_version"),
        Index(
            "uq_ib_instruments_isin",
            "isin",
            unique=True,
            postgresql_where=text("isin IS NOT NULL AND status <> 'merged' AND is_deleted = false"),
        ),
        Index("ix_ib_instruments_nse_symbol", "nse_symbol"),
        Index("ix_ib_instruments_bse_code", "bse_code"),
        Index("ix_ib_instruments_amfi_code", "amfi_code"),
        Index("ix_ib_instruments_ticker", "ticker", postgresql_where=text("ticker IS NOT NULL")),
        Index("ix_ib_instruments_status", "status"),
        Index(
            "ix_ib_instruments_name_trgm",
            "name",
            postgresql_using="gin",
            postgresql_ops={"name": "gin_trgm_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    isin: Mapped[str | None] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    short_name: Mapped[str | None] = mapped_column(Text)
    asset_class: Mapped[str] = mapped_column(Text)
    sub_class: Mapped[str | None] = mapped_column(Text)
    nse_symbol: Mapped[str | None] = mapped_column(Text)
    bse_code: Mapped[str | None] = mapped_column(Text)
    amfi_code: Mapped[str | None] = mapped_column(Text)
    ticker: Mapped[str | None] = mapped_column(Text)
    exchange: Mapped[str | None] = mapped_column(Text)
    country: Mapped[str] = mapped_column(Text, server_default=text("'IN'"))
    currency: Mapped[str] = mapped_column(Text, server_default=text("'INR'"))
    sector: Mapped[str | None] = mapped_column(Text)
    crest_sector: Mapped[str | None] = mapped_column(Text)
    mf_category: Mapped[str | None] = mapped_column(Text)
    fund_house: Mapped[str | None] = mapped_column(Text)
    plan: Mapped[str | None] = mapped_column(Text)
    option: Mapped[str | None] = mapped_column("option", Text)
    expense_ratio: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))
    status: Mapped[str] = mapped_column(Text, server_default=text("'unverified'"))
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_instruments.id")
    )
    verified_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source: Mapped[str | None] = mapped_column(Text)
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class InstrumentAlias(StandardColumns, Base):
    __tablename__ = "ib_instrument_aliases"
    __table_args__ = (
        CheckConstraint(_in("alias_type", ALIAS_TYPES), name="alias_type"),
        # One live alias per spelling and type: it points to exactly one instrument.
        Index(
            "uq_ib_instrument_aliases_alias_live",
            "alias_normalised",
            "alias_type",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index("ix_ib_instrument_aliases_alias_normalised", "alias_normalised"),
        Index("ix_ib_instrument_aliases_instrument_id", "instrument_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    instrument_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ib_instruments.id"))
    alias_normalised: Mapped[str] = mapped_column(Text)
    alias_type: Mapped[str] = mapped_column(Text)
    confirmed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    source_upload_id: Mapped[Any | None] = mapped_column(UUID(as_uuid=True))
