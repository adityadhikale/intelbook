"""ib_accounts (PLAN.md M2, §9.3, §18.4).

Where a holder's assets sit: demat, PMS, MF platform, folio and so on. The Account Code is
unique within the client and stays reserved after a soft delete. A composite foreign key
(holder, client) makes the database refuse a holder from another client. A closed account
has a closing date and an active one has none. ib_app gets SELECT, INSERT and UPDATE, never
DELETE, with row-level security as on every ib_ table. The product link (product_id) is added
with the products table.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ib_accounts"
FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TYPES = (
    "demat", "pms", "mf_platform", "mf_folio", "etf_demat", "offshore_fund", "us_broker",
    "aif", "bank", "nps", "bond", "fd", "other",
)  # fmt: skip


def _user_fk(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["ib_users.id"], name=f"fk_{TABLE}_{column}_ib_users")


def upgrade() -> None:
    op.create_unique_constraint("uq_ib_holders_id_client_id", "ib_holders", ["id", "client_id"])
    op.create_table(
        TABLE,
        sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("client_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("holder_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("account_code", sa.Text(), nullable=False),
        sa.Column("label", sa.Text()),
        sa.Column("account_type", sa.Text(), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("external_ref", sa.Text()),
        sa.Column("depository", sa.Text()),
        sa.Column("dp_id", sa.Text()),
        sa.Column("currency", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("is_advised", sa.Boolean(), nullable=False),
        sa.Column("sleeve", sa.Text()),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("opened_on", sa.Date()),
        sa.Column("closed_on", sa.Date()),
        sa.Column("notes", sa.Text()),
        sa.Column("data_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("created_by", pg.UUID(as_uuid=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("updated_by", pg.UUID(as_uuid=True)),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_by", pg.UUID(as_uuid=True)),
        sa.Column("deleted_reason", sa.Text()),
        sa.CheckConstraint(
            "account_type IN (" + ",".join(repr(t) for t in TYPES) + ")",
            name="ck_ib_accounts_account_type",
        ),
        sa.CheckConstraint("status IN ('active','closed')", name="ck_ib_accounts_status"),
        sa.CheckConstraint("depository IN ('NSDL','CDSL')", name="ck_ib_accounts_depository"),
        sa.CheckConstraint("account_code ~ '^[A-Z0-9-]{2,20}$'",
                           name="ck_ib_accounts_account_code"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_accounts_currency"),
        sa.CheckConstraint("(status = 'closed') = (closed_on IS NOT NULL)",
                           name="ck_ib_accounts_closed_on"),
        sa.CheckConstraint("closed_on >= opened_on", name="ck_ib_accounts_dates"),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_accounts_data_version"),
        sa.ForeignKeyConstraint(["client_id"], ["ib_clients.id"],
                                name="fk_ib_accounts_client_id_ib_clients"),
        sa.ForeignKeyConstraint(
            ["holder_id", "client_id"], ["ib_holders.id", "ib_holders.client_id"],
            name="fk_ib_accounts_holder_id_client_id_ib_holders",
        ),
        *[_user_fk(c) for c in ("created_by", "updated_by", "deleted_by")],
        sa.PrimaryKeyConstraint("id", name="pk_ib_accounts"),
        sa.UniqueConstraint("client_id", "account_code",
                            name="uq_ib_accounts_client_id_account_code"),
    )  # fmt: skip
    op.create_index(
        "ix_ib_accounts_client_id",
        TABLE,
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_ib_accounts_holder_id",
        TABLE,
        ["holder_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )

    op.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY{list(FOREIGN_ROLES)!r}::text[] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON {TABLE} FROM %I', r);
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO ib_app")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ib_app_all ON {TABLE} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
    )


def downgrade() -> None:
    op.drop_table(TABLE)  # its indexes, grants and policy go with it
    op.drop_constraint("uq_ib_holders_id_client_id", "ib_holders", type_="unique")
