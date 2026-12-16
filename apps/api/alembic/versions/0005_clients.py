"""ib_clients and ib_client_business_lines (PLAN.md v1.6 M2, §18.4).

Standard columns, lowercase checked values, a unique Client ID ("CCL-" and 6 digits; codes of
soft-deleted clients stay reserved) and data_version. A client is in one or more business
lines (RIA, PMS, Outer PMS) with one category in each; Outer PMS has none. ib_app gets
SELECT, INSERT and UPDATE, never DELETE (§18.1, §22.5). Row-level security with the ib_app
policy, as on every ib_ table.

default_benchmark_id has no foreign key yet: ib_benchmarks arrives in Phase 2, and the
migration that creates it adds the key.

Every *_by column and relationship_manager_id reference ib_users without ON DELETE, so
ib_delete_user() reports "in_use" for anyone a client row points at (§5.1).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_DEFAULT = sa.text("gen_random_uuid()")
FOREIGN_ROLES = ("anon", "authenticated", "service_role")


TABLES = ("ib_clients", "ib_client_business_lines")


def _user_fk(table: str, column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["ib_users.id"], name=f"fk_{table}_{column}_ib_users")


def _standard_columns() -> list[sa.Column[object]]:
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("created_by", pg.UUID(as_uuid=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.Column("updated_by", pg.UUID(as_uuid=True)),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        sa.Column("deleted_by", pg.UUID(as_uuid=True)),
        sa.Column("deleted_reason", sa.Text()),
    ]


def _standard_fks(table: str) -> list[sa.ForeignKeyConstraint]:
    return [_user_fk(table, c) for c in ("created_by", "updated_by", "deleted_by")]


def upgrade() -> None:
    op.create_table(
        "ib_clients",
        sa.Column("id", pg.UUID(as_uuid=True), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("client_code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("client_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("onboarding_date", sa.Date()),
        sa.Column("relationship_manager_id", pg.UUID(as_uuid=True)),
        sa.Column("risk_profile", sa.Text()),
        sa.Column("default_benchmark_id", pg.UUID(as_uuid=True)),
        sa.Column("data_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("notes", sa.Text()),
        sa.Column("metadata", pg.JSONB()),
        *_standard_columns(),
        sa.CheckConstraint(
            "client_type IN ('family','individual','corporate','trust')",
            name="ck_ib_clients_client_type",
        ),
        sa.CheckConstraint(
            "status IN ('prospect','active','paused','closed')", name="ck_ib_clients_status"
        ),
        sa.CheckConstraint(
            "risk_profile IN ('conservative','moderate','balanced','growth','aggressive')",
            name="ck_ib_clients_risk_profile",
        ),
        sa.CheckConstraint("client_code ~ '^CCL-[0-9]{6}$'", name="ck_ib_clients_client_code"),
        sa.CheckConstraint("data_version >= 0", name="ck_ib_clients_data_version"),
        _user_fk("ib_clients", "relationship_manager_id"),
        *_standard_fks("ib_clients"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_clients"),
        sa.UniqueConstraint("client_code", name="uq_ib_clients_client_code"),
    )
    op.create_index(
        "ix_ib_clients_name_live",
        "ib_clients",
        ["name"],
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.create_index(
        "ix_ib_clients_relationship_manager_id", "ib_clients", ["relationship_manager_id"]
    )

    op.create_table(
        "ib_client_business_lines",
        sa.Column("id", pg.UUID(as_uuid=True), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("client_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("business_line", sa.Text(), nullable=False),
        sa.Column("category", sa.Text()),
        *_standard_columns(),
        sa.CheckConstraint(
            "business_line IN ('ria','pms','outer_pms')",
            name="ck_ib_client_business_lines_business_line",
        ),
        sa.CheckConstraint(
            "(business_line = 'ria' AND category IN ('individual','non_individual'))"
            " OR (business_line = 'pms' AND category IN ('individual','non_individual','nri'))"
            " OR (business_line = 'outer_pms' AND category IS NULL)",
            name="ck_ib_client_business_lines_category",
        ),
        sa.ForeignKeyConstraint(
            ["client_id"],
            ["ib_clients.id"],
            name="fk_ib_client_business_lines_client_id_ib_clients",
        ),
        *_standard_fks("ib_client_business_lines"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_client_business_lines"),
    )
    op.create_index(
        "ix_ib_client_business_lines_client_id_business_line",
        "ib_client_business_lines",
        ["client_id", "business_line"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )

    for table in TABLES:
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


def downgrade() -> None:
    op.drop_index(
        "ix_ib_client_business_lines_client_id_business_line",
        table_name="ib_client_business_lines",
    )
    op.drop_table("ib_client_business_lines")
    op.drop_index("ix_ib_clients_relationship_manager_id", table_name="ib_clients")
    op.drop_index("ix_ib_clients_name_live", table_name="ib_clients")
    op.drop_table("ib_clients")
