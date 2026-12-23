"""Template versions (PLAN.md §9.7, §18.3): the Excel template specs IntelBook reads and writes.

`sheet_definitions` is the whole spec JSON. At most one version is current (downloads use it),
and the current one is always accepted for upload. created_by is empty for a version that came
with a release of IntelBook. The app adds those itself on first use, so nothing is seeded here.

Revision ID: 0019
Revises: 0018
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0019"
down_revision: str | None = "0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TABLE = "ib_template_versions"


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("version_code", sa.Text(), nullable=False),
        sa.Column("sheet_definitions", pg.JSONB(), nullable=False),
        sa.Column("spec_checksum", sa.Text(), nullable=False),
        sa.Column("is_current", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("accepted_for_upload", sa.Boolean(), server_default=sa.text("true"),
                  nullable=False),
        sa.Column("activated_at", sa.DateTime(timezone=True)),
        sa.Column("created_by", pg.UUID(as_uuid=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name=f"pk_{TABLE}"),
        sa.UniqueConstraint("version_code", name=f"uq_{TABLE}_version_code"),
        sa.ForeignKeyConstraint(
            ["created_by"], ["ib_users.id"], name=f"fk_{TABLE}_created_by_ib_users"
        ),
        sa.CheckConstraint(
            r"version_code ~ '^IB-T[1-9][0-9]*\.[0-9]+$'", name=op.f(f"ck_{TABLE}_version_code")
        ),
        sa.CheckConstraint(
            "accepted_for_upload OR NOT is_current", name=op.f(f"ck_{TABLE}_current_accepted")
        ),
    )  # fmt: skip
    op.create_index(
        f"uq_{TABLE}_current", TABLE, ["is_current"], unique=True, postgresql_where="is_current"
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
    op.drop_table(TABLE)
