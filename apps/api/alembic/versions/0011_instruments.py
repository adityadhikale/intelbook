"""ib_instruments and ib_instrument_aliases (PLAN.md M6, §18.6).

The instrument master: one row per security, ISIN first. The seed loaders (NSE equity list, BSE
scrip master, AMFI scheme master) fill it; the Admin screens edit, verify and merge it. Aliases
hold spelling variants so an uploaded name finds its instrument again. ib_app gets SELECT, INSERT
and UPDATE, never DELETE, with row-level security as on every ib_ table.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-17
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
ASSET_CLASSES = (
    "equity", "unlisted_equity", "mutual_fund", "etf", "reit", "invit", "us_equity",
    "offshore_fund", "aif", "bond", "fd", "nps", "cash", "payable", "structured", "other",
)  # fmt: skip


def _in(values: tuple[str, ...]) -> str:
    return ",".join(repr(v) for v in values)


def _std(table: str) -> list[Any]:
    def user_fk(column: str) -> sa.ForeignKeyConstraint:
        return sa.ForeignKeyConstraint(
            [column], ["ib_users.id"], name=f"fk_{table}_{column}_ib_users"
        )

    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("created_by", pg.UUID(as_uuid=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("updated_by", pg.UUID(as_uuid=True)),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_by", pg.UUID(as_uuid=True)),
        sa.Column("deleted_reason", sa.Text()),
        *[user_fk(c) for c in ("created_by", "updated_by", "deleted_by")],
    ]  # fmt: skip


def _id() -> sa.Column:
    return sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                     nullable=False)  # fmt: skip


def _version() -> sa.Column:
    return sa.Column("data_version", sa.Integer(), server_default=sa.text("0"), nullable=False)


def _secure(table: str) -> None:
    op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY{list(FOREIGN_ROLES)!r}::text[] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON {table} FROM %I', r);
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO ib_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ib_app_all ON {table} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
    )


def upgrade() -> None:
    op.create_table(
        "ib_instruments",
        _id(),
        sa.Column("isin", sa.Text()),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("short_name", sa.Text()),
        sa.Column("asset_class", sa.Text(), nullable=False),
        sa.Column("sub_class", sa.Text()),
        sa.Column("nse_symbol", sa.Text()),
        sa.Column("bse_code", sa.Text()),
        sa.Column("amfi_code", sa.Text()),
        sa.Column("ticker", sa.Text()),
        sa.Column("exchange", sa.Text()),
        sa.Column("country", sa.Text(), server_default=sa.text("'IN'"), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("sector", sa.Text()),
        sa.Column("crest_sector", sa.Text()),
        sa.Column("mf_category", sa.Text()),
        sa.Column("plan", sa.Text()),
        sa.Column("option", sa.Text()),
        sa.Column("expense_ratio", sa.Numeric(9, 6)),
        sa.Column("status", sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
        sa.Column("merged_into_id", pg.UUID(as_uuid=True)),
        sa.Column("verified_by", pg.UUID(as_uuid=True)),
        sa.Column("verified_at", sa.DateTime(timezone=True)),
        sa.Column("source", sa.Text()),
        _version(),
        *_std("ib_instruments"),
        sa.CheckConstraint(f"asset_class IN ({_in(ASSET_CLASSES)})",
                           name="ck_ib_instruments_asset_class"),
        sa.CheckConstraint("status IN ('active','unverified','delisted','merged')",
                           name="ck_ib_instruments_status"),
        sa.CheckConstraint("source IN ('nse','bse','amfi','vendor','manual','upload')",
                           name="ck_ib_instruments_source"),
        sa.CheckConstraint("plan IN ('direct','regular')", name="ck_ib_instruments_plan"),
        sa.CheckConstraint("\"option\" IN ('growth','idcw')", name="ck_ib_instruments_option"),
        sa.CheckConstraint("isin ~ '^[A-Z]{2}[A-Z0-9]{9}[0-9]$'", name="ck_ib_instruments_isin"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_instruments_currency"),
        sa.CheckConstraint("country ~ '^[A-Z]{2}$'", name="ck_ib_instruments_country"),
        sa.CheckConstraint("(status = 'merged') = (merged_into_id IS NOT NULL)",
                           name="ck_ib_instruments_merged"),
        sa.CheckConstraint("merged_into_id IS DISTINCT FROM id",
                           name="ck_ib_instruments_merged_self"),
        sa.CheckConstraint("expense_ratio >= 0", name="ck_ib_instruments_expense_ratio"),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_instruments_data_version"),
        sa.ForeignKeyConstraint(["merged_into_id"], ["ib_instruments.id"],
                                name="fk_ib_instruments_merged_into_id_ib_instruments"),
        sa.ForeignKeyConstraint(["verified_by"], ["ib_users.id"],
                                name="fk_ib_instruments_verified_by_ib_users"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_instruments"),
    )  # fmt: skip
    live_isin = sa.text("isin IS NOT NULL AND status <> 'merged' AND is_deleted = false")
    op.create_index("uq_ib_instruments_isin", "ib_instruments", ["isin"], unique=True,
                    postgresql_where=live_isin)  # fmt: skip
    for column in ("nse_symbol", "bse_code", "amfi_code", "status"):
        op.create_index(f"ix_ib_instruments_{column}", "ib_instruments", [column])
    # Candidate pre-filter for the fuzzy name match and the search box (pg_trgm).
    op.execute(
        "CREATE INDEX ix_ib_instruments_name_trgm ON ib_instruments USING gin (name gin_trgm_ops)"
    )

    op.create_table(
        "ib_instrument_aliases",
        _id(),
        sa.Column("instrument_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("alias_normalised", sa.Text(), nullable=False),
        sa.Column("alias_type", sa.Text(), nullable=False),
        sa.Column("confirmed_by", pg.UUID(as_uuid=True)),
        sa.Column("source_upload_id", pg.UUID(as_uuid=True)),
        *_std("ib_instrument_aliases"),
        sa.CheckConstraint("alias_type IN ('name','symbol','scheme_code','old_name','ticker')",
                           name="ck_ib_instrument_aliases_alias_type"),
        sa.ForeignKeyConstraint(["instrument_id"], ["ib_instruments.id"],
                                name="fk_ib_instrument_aliases_instrument_id_ib_instruments"),
        sa.ForeignKeyConstraint(["confirmed_by"], ["ib_users.id"],
                                name="fk_ib_instrument_aliases_confirmed_by_ib_users"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_instrument_aliases"),
    )  # fmt: skip
    op.create_index("uq_ib_instrument_aliases_alias_live", "ib_instrument_aliases",
                    ["alias_normalised", "alias_type"], unique=True,
                    postgresql_where=sa.text("is_deleted = false"))  # fmt: skip
    op.create_index("ix_ib_instrument_aliases_alias_normalised", "ib_instrument_aliases",
                    ["alias_normalised"])  # fmt: skip
    op.create_index("ix_ib_instrument_aliases_instrument_id", "ib_instrument_aliases",
                    ["instrument_id"])  # fmt: skip

    for table in ("ib_instruments", "ib_instrument_aliases"):
        _secure(table)


def downgrade() -> None:
    op.drop_table("ib_instrument_aliases")
    op.drop_table("ib_instruments")
