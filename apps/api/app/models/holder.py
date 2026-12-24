"""ib_holders: the legal owners inside a client (PLAN.md M2, §18.4). Client → Holder → Account."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.models.standard import StandardColumns

HOLDER_TYPES = ("individual", "huf", "company", "trust", "llp", "partnership")
TAX_STATUSES = ("resident", "nri", "huf", "company", "trust", "other")
# Holder Code: 2 to 12 of A to Z, 0 to 9 and "-" (M2). Unique within the client, for good.
HOLDER_CODE_PATTERN = r"^[A-Z0-9-]{2,12}$"


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


class Holder(StandardColumns, Base):
    __tablename__ = "ib_holders"
    __table_args__ = (
        CheckConstraint(_in("holder_type", HOLDER_TYPES), name="holder_type"),
        CheckConstraint(_in("tax_status", TAX_STATUSES), name="tax_status"),
        CheckConstraint(f"holder_code ~ '{HOLDER_CODE_PATTERN}'", name="holder_code"),
        CheckConstraint("pan_last_four ~ '^[0-9]{3}[A-Z]$'", name="pan_last_four"),
        # The three PAN columns are set and cleared together.
        CheckConstraint(
            "(pan_encrypted IS NULL) = (pan_last_four IS NULL)"
            " AND (pan_encrypted IS NULL) = (pan_hash IS NULL)",
            name="pan_columns",
        ),
        CheckConstraint("data_version >= 0", name="data_version"),
        UniqueConstraint("client_id", "holder_code", name="uq_ib_holders_client_id_holder_code"),
        # Lets ib_accounts point at (holder, client) so an account's holder is in its client.
        UniqueConstraint("id", "client_id", name="uq_ib_holders_id_client_id"),
        Index("ix_ib_holders_pan_hash", "pan_hash", postgresql_where=text("is_deleted = false")),
        Index(
            "uq_ib_holders_client_id_pan_hash_live",
            "client_id",
            "pan_hash",
            unique=True,
            postgresql_where=text("is_deleted = false AND pan_hash IS NOT NULL"),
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
    holder_code: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    holder_type: Mapped[str] = mapped_column(Text)
    relation: Mapped[str | None] = mapped_column(Text)
    pan_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary)
    pan_last_four: Mapped[str | None] = mapped_column(Text)
    pan_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    tax_status: Mapped[str | None] = mapped_column(Text)
    kyc_status: Mapped[str | None] = mapped_column(Text)  # free text in the plan (§18.4)
    address: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text)
    data_version: Mapped[int] = mapped_column(Integer, server_default=text("0"))
