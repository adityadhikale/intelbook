"""ib_products, ib_client_investments, ib_fee_schedules (PLAN.md M8, §18.4).

CREST's products (seeded with the list agreed on 16-Dec-2026), one account's investment in a
product, and append-only effective-dated fee terms. ib_accounts gains product_id. ib_app gets
SELECT, INSERT and UPDATE, never DELETE, with row-level security as on every ib_ table.

The product types of Pinetree, Countercyclical and ARGA are not confirmed by research yet
(PLAN §31 item 4): they are seeded as "other", and an Admin sets them in the portal. No fee
terms are seeded.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-17
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
SEEDS = (
    ("RIA Only", "ria", "advisory"),
    ("CREST Value Fund", "pms", "pms"),
    ("Alpha Yield Fund", "pms", "pms"),
    ("Pinetree", "outer_pms", "other"),
    ("Countercyclical", "outer_pms", "other"),
    ("ARGA", "outer_pms", "other"),
    ("Maximal", "outer_pms", "pms"),
    ("Alt", "outer_pms", "pms"),
    ("Others", "outer_pms", "other"),
)  # fmt: skip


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
        "ib_products",
        _id(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("business_line", sa.Text(), nullable=False),
        sa.Column("product_type", sa.Text(), nullable=False),
        sa.Column("manager", sa.Text()),
        sa.Column("mandate", sa.Text()),
        sa.Column("currency", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("inception_date", sa.Date()),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        _version(),
        *_std("ib_products"),
        sa.CheckConstraint("business_line IN ('ria','pms','outer_pms')",
                           name="ck_ib_products_business_line"),
        sa.CheckConstraint(
            "product_type IN ('pms','offshore_fund','aif','mf','advisory','other')",
            name="ck_ib_products_product_type",
        ),
        sa.CheckConstraint("status IN ('active','closed')", name="ck_ib_products_status"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_products_currency"),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_products_data_version"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_products"),
    )  # fmt: skip
    op.create_index("uq_ib_products_name_live", "ib_products", ["name"], unique=True,
                    postgresql_where=sa.text("is_deleted = false"))  # fmt: skip
    products = sa.table(
        "ib_products",
        sa.column("name", sa.Text()),
        sa.column("business_line", sa.Text()),
        sa.column("product_type", sa.Text()),
    )
    op.bulk_insert(products, [
        {"name": n, "business_line": line, "product_type": kind} for n, line, kind in SEEDS
    ])  # fmt: skip

    op.create_table(
        "ib_client_investments",
        _id(),
        sa.Column("account_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("product_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date()),
        sa.Column("committed_amount", sa.Numeric(20, 4)),
        sa.Column("subscribed_amount", sa.Numeric(20, 4)),
        sa.Column("currency", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        _version(),
        *_std("ib_client_investments"),
        sa.CheckConstraint("status IN ('committed','active','redeemed')",
                           name="ck_ib_client_investments_status"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_client_investments_currency"),
        sa.CheckConstraint("committed_amount >= 0 AND subscribed_amount >= 0",
                           name="ck_ib_client_investments_amounts"),
        sa.CheckConstraint("end_date >= start_date", name="ck_ib_client_investments_dates"),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_client_investments_data_version"),
        sa.ForeignKeyConstraint(["account_id"], ["ib_accounts.id"],
                                name="fk_ib_client_investments_account_id_ib_accounts"),
        sa.ForeignKeyConstraint(["product_id"], ["ib_products.id"],
                                name="fk_ib_client_investments_product_id_ib_products"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_client_investments"),
    )  # fmt: skip
    op.create_index(
        "uq_ib_client_investments_account_product_start_live", "ib_client_investments",
        ["account_id", "product_id", "start_date"], unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )  # fmt: skip
    op.create_index("ix_ib_client_investments_product_id", "ib_client_investments", ["product_id"])

    op.create_table(
        "ib_fee_schedules",
        _id(),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("scope_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("fee_party", sa.Text(), nullable=False),
        sa.Column("operation_fee_pct", sa.Numeric(9, 4)),
        sa.Column("management_fee_pct", sa.Numeric(9, 4)),
        sa.Column("performance_fee_pct", sa.Numeric(9, 4)),
        sa.Column("hurdle_pct", sa.Numeric(9, 4)),
        sa.Column("high_water_mark", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("catch_up", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("crystallisation", sa.Text()),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date()),
        sa.Column("approved_by", pg.UUID(as_uuid=True)),
        sa.Column("notes", sa.Text()),
        *_std("ib_fee_schedules"),
        sa.CheckConstraint("scope IN ('product_default','client_investment','crest_client')",
                           name="ck_ib_fee_schedules_scope"),
        sa.CheckConstraint("fee_party IN ('product_manager','crest')",
                           name="ck_ib_fee_schedules_fee_party"),
        sa.CheckConstraint("crystallisation IN ('annual','on_exit')",
                           name="ck_ib_fee_schedules_crystallisation"),
        sa.CheckConstraint(
            "coalesce(operation_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(management_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(performance_fee_pct, 0) BETWEEN 0 AND 100"
            " AND coalesce(hurdle_pct, 0) BETWEEN 0 AND 100",
            name="ck_ib_fee_schedules_percentages",
        ),
        sa.CheckConstraint("effective_to > effective_from", name="ck_ib_fee_schedules_dates"),
        sa.ForeignKeyConstraint(["approved_by"], ["ib_users.id"],
                                name="fk_ib_fee_schedules_approved_by_ib_users"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_fee_schedules"),
    )  # fmt: skip
    open_row = sa.text("effective_to IS NULL AND is_deleted = false")
    op.create_index("uq_ib_fee_schedules_open", "ib_fee_schedules",
                    ["scope", "scope_id", "fee_party"], unique=True,
                    postgresql_where=open_row)  # fmt: skip
    op.create_index("ix_ib_fee_schedules_scope", "ib_fee_schedules", ["scope", "scope_id"])

    for table in ("ib_products", "ib_client_investments", "ib_fee_schedules"):
        _secure(table)

    op.add_column("ib_accounts", sa.Column("product_id", pg.UUID(as_uuid=True)))
    op.create_foreign_key("fk_ib_accounts_product_id_ib_products", "ib_accounts", "ib_products",
                          ["product_id"], ["id"])  # fmt: skip
    op.create_index("ix_ib_accounts_product_id", "ib_accounts", ["product_id"],
                    postgresql_where=sa.text("is_deleted = false"))  # fmt: skip


def downgrade() -> None:
    op.drop_index("ix_ib_accounts_product_id", table_name="ib_accounts")
    op.drop_constraint("fk_ib_accounts_product_id_ib_products", "ib_accounts", type_="foreignkey")
    op.drop_column("ib_accounts", "product_id")
    op.drop_table("ib_fee_schedules")
    op.drop_table("ib_client_investments")
    op.drop_table("ib_products")
