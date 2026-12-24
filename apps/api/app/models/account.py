"""ib_accounts: where a holder's assets sit (PLAN.md M2, §9.3 Accounts sheet, §18.4).

Client → Holder → Account. The Account Code is unique within the client for good (a deleted
account keeps its code). The holder must belong to the same client: a composite foreign key
makes the database refuse anything else. A PMS account links to its product.
"""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

ACCOUNT_TYPES = (
    "demat", "pms", "mf_platform", "mf_folio", "etf_demat", "offshore_fund", "us_broker",
    "aif", "bank", "nps", "bond", "fd", "other",
)  # fmt: skip
ACCOUNT_STATUSES = ("active", "closed")
DEPOSITORIES = ("NSDL", "CDSL")
# Account Code: 2 to 20 of A to Z, 0 to 9 and "-" (M2). Unique within the client, for good.
ACCOUNT_CODE_PATTERN = r"^[A-Z0-9-]{2,20}$"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class Account(StandardColumns, Base):
    __tablename__ = "ib_accounts"
    __table_args__ = (
        CheckConstraint(_in("account_type", ACCOUNT_TYPES), name="account_type"),
        CheckConstraint(_in("status", ACCOUNT_STATUSES), name="status"),
        CheckConstraint(_in("depository", DEPOSITORIES), name="depository"),
        CheckConstraint(f"account_code ~ '{ACCOUNT_CODE_PATTERN}'", name="account_code"),
        CheckConstraint("currency ~ '^[A-Z]{3}$'", name="currency"),
        # A closed account says when; an active one has no closing date.
        CheckConstraint("(status = 'closed') = (closed_on IS NOT NULL)", name="closed_on"),
        CheckConstraint("closed_on >= opened_on", name="dates"),
        CheckConstraint("data_version >= 0", name="data_version"),
        UniqueConstraint("client_id", "account_code", name="uq_ib_accounts_client_id_account_code"),
        ForeignKeyConstraint(
            ["holder_id", "client_id"],
            ["ib_holders.id", "ib_holders.client_id"],
            name="fk_ib_accounts_holder_id_client_id_ib_holders",
        ),
        Index(
            "ix_ib_accounts_client_id",
            "client_id",
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_ib_accounts_product_id",
            "product_id",
            postgresql_where=text("is_deleted = false"),
        ),
        Index(
            "ix_ib_accounts_holder_id",
            "holder_id",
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
    client_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("ib_clients.id"))
    holder_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    account_code: Mapped[str] = mapped_column(Text)
    label: Mapped[str | None] = mapped_column(Text)
    account_type: Mapped[str] = mapped_column(Text)
    provider: Mapped[str] = mapped_column(Text)
    external_ref: Mapped[str | None] = mapped_column(Text)
    depository: Mapped[str | None] = mapped_column(Text)
    dp_id: Mapped[str | None] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text, server_default=text("'INR'"))
    is_advised: Mapped[bool] = mapped_column(Boolean)
    product_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ib_products.id")
    )
    sleeve: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'active'"))
    opened_on: Mapped[date | None] = mapped_column(Date)
    closed_on: Mapped[date | None] = mapped_column(Date)
    notes: Mapped[str | None] = mapped_column(Text)
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
