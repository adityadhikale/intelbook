"""ib_holders (PLAN.md M2, §18.4, §22.4).

The legal owners inside a client: a Holder Code unique within the client (deleted holders
keep theirs), holder type, tax status and the PAN, stored only encrypted with its last four
characters for display and an HMAC (pan_hash) to find the same PAN twice. The three PAN
columns are set or cleared together. ib_app gets SELECT, INSERT and UPDATE, never DELETE,
with row-level security as on every ib_ table.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ib_holders"
FOREIGN_ROLES = ("anon", "authenticated", "service_role")


def _user_fk(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["ib_users.id"], name=f"fk_{TABLE}_{column}_ib_users")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("client_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("holder_code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("holder_type", sa.Text(), nullable=False),
        sa.Column("relation", sa.Text()),
        sa.Column("pan_encrypted", sa.LargeBinary()),
        sa.Column("pan_last_four", sa.Text()),
        sa.Column("pan_hash", sa.LargeBinary()),
        sa.Column("date_of_birth", sa.Date()),
        sa.Column("tax_status", sa.Text()),
        sa.Column("kyc_status", sa.Text()),
        sa.Column("address", pg.JSONB()),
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
            "holder_type IN ('individual','huf','company','trust','llp','partnership')",
            name="ck_ib_holders_holder_type",
        ),
        sa.CheckConstraint(
            "tax_status IN ('resident','nri','huf','company','trust','other')",
            name="ck_ib_holders_tax_status",
        ),
        sa.CheckConstraint("holder_code ~ '^[A-Z0-9-]{2,12}$'", name="ck_ib_holders_holder_code"),
        sa.CheckConstraint("pan_last_four ~ '^[0-9]{3}[A-Z]$'", name="ck_ib_holders_pan_last_four"),
        sa.CheckConstraint(
            "(pan_encrypted IS NULL) = (pan_last_four IS NULL)"
            " AND (pan_encrypted IS NULL) = (pan_hash IS NULL)",
            name="ck_ib_holders_pan_columns",
        ),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_holders_data_version"),
        sa.ForeignKeyConstraint(["client_id"], ["ib_clients.id"],
                                name="fk_ib_holders_client_id_ib_clients"),
        *[_user_fk(c) for c in ("created_by", "updated_by", "deleted_by")],
        sa.PrimaryKeyConstraint("id", name="pk_ib_holders"),
        sa.UniqueConstraint("client_id", "holder_code", name="uq_ib_holders_client_id_holder_code"),
    )  # fmt: skip
    op.create_index(
        "ix_ib_holders_pan_hash",
        TABLE,
        ["pan_hash"],
        postgresql_where=sa.text("is_deleted = false"),
    )
    # One live holder per PAN within a client, even when two saves race.
    op.create_index(
        "uq_ib_holders_client_id_pan_hash_live",
        TABLE,
        ["client_id", "pan_hash"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false AND pan_hash IS NOT NULL"),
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
