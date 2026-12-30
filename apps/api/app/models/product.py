"""Products, client investments and fee schedules (PLAN.md M8, §18.4).

A product is something CREST advises or manages (a PMS strategy, an advisory mandate, an
outside fund). A client investment is one account's investment in one product. A fee
schedule is an effective-dated set of fee terms: the product's default, one client
investment's own, or CREST's own advisory fee for a client. The benchmark link
(benchmark_id) joins with the benchmarks table.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

BUSINESS_LINES = ("ria", "pms", "outer_pms")
PRODUCT_TYPES = ("pms", "offshore_fund", "aif", "mf", "advisory", "other")
PRODUCT_STATUSES = ("active", "closed")
INVESTMENT_STATUSES = ("committed", "active", "redeemed")
FEE_SCOPES = ("product_default", "client_investment", "crest_client")
FEE_PARTIES = ("product_manager", "crest")
CRYSTALLISATIONS = ("annual", "on_exit")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class Product(StandardColumns, Base):
    __tablename__ = "ib_products"
    __table_args__ = (
        CheckConstraint(_in("business_line", BUSINESS_LINES), name="business_line"),
        CheckConstraint(_in("product_type", PRODUCT_TYPES), name="product_type"),
        CheckConstraint(_in("status", PRODUCT_STATUSES), name="status"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("data_version >= 0", name="data_version"),
        # The name is unique among live products; a deleted product frees its name.
        Index(
            "uq_ib_products_name_live",
            "name",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    name: Mapped[str] = mapped_column(Text)
    business_line: Mapped[str] = mapped_column(Text)
    product_type: Mapped[str] = mapped_column(Text)
    manager: Mapped[str | None] = mapped_column(Text)
    mandate: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text, server_default=text("'INR'"))
    inception_date: Mapped[date | None] = mapped_column(Date)
    benchmark_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_benchmarks.id")
    )
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class ClientInvestment(StandardColumns, Base):
    __tablename__ = "ib_client_investments"
    __table_args__ = (
        CheckConstraint(_in("status", INVESTMENT_STATUSES), name="status"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        CheckConstraint("committed_amount >= 0 AND subscribed_amount >= 0", name="amounts"),
        CheckConstraint("end_date >= start_date", name="dates"),
        CheckConstraint("data_version >= 0", name="data_version"),
        # The template's natural key (§10.4): one investment per account, product and start.
        Index(
            "uq_ib_client_investments_account_product_start_live",
            "account_id",
            "product_id",
            "start_date",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
        Index("ix_ib_client_investments_product_id", "product_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ib_accounts.id"))
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ib_products.id"))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date | None] = mapped_column(Date)
    committed_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    subscribed_amount: Mapped[Decimal | None] = mapped_column(Numeric(20, 4))
    currency: Mapped[str] = mapped_column(Text, server_default=text("'INR'"))
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class FeeSchedule(StandardColumns, Base):
    """Append-only terms: a change closes the open row and adds a new one."""

    __tablename__ = "ib_fee_schedules"
    __table_args__ = (
        CheckConstraint(_in("scope", FEE_SCOPES), name="scope"),
        CheckConstraint(_in("fee_party", FEE_PARTIES), name="fee_party"),
        CheckConstraint(_in("crystallisation", CRYSTALLISATIONS), name="crystallisation"),
        CheckConstraint(
            "coalesce(operation_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(management_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(performance_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(hurdle_pct, 0) BETWEEN 0 AND 100",
            name="percentages",
        ),
        CheckConstraint("effective_to > effective_from", name="dates"),
        # At most one open row (no end date) per party and scope.
        Index(
            "uq_ib_fee_schedules_open",
            "scope",
            "scope_id",
            "fee_party",
            unique=True,
            postgresql_where=text("effective_to IS NULL AND is_deleted = false"),
        ),
        Index("ix_ib_fee_schedules_scope", "scope", "scope_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    scope: Mapped[str] = mapped_column(Text)
    # The product, the client investment or the client, by scope (no foreign key: it points
    # at three tables; the service checks it exists).
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    fee_party: Mapped[str] = mapped_column(Text)
    operation_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))
    management_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))
    performance_fee_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))
    hurdle_pct: Mapped[Decimal | None] = mapped_column(Numeric(9, 4))
    high_water_mark: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    catch_up: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    crystallisation: Mapped[str | None] = mapped_column(Text)
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_users.id")
    )
    notes: Mapped[str | None] = mapped_column(Text)


class ProductNav(StandardColumns, Base):
    """A product's value per unit on a day; entering a day again replaces its figure."""

    __tablename__ = "ib_product_navs"
    __table_args__ = (
        CheckConstraint("nav > 0", name="nav"),
        Index(
            "uq_ib_product_navs_product_date_live",
            "product_id",
            "nav_date",
            unique=True,
            postgresql_where=text("is_deleted = false"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        insert_sentinel=True,
        server_default=text("gen_random_uuid()"),
    )
    product_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ib_products.id"))
    nav_date: Mapped[date] = mapped_column(Date)
    nav: Mapped[Decimal] = mapped_column(Numeric(20, 8))
    source: Mapped[str] = mapped_column(Text)
