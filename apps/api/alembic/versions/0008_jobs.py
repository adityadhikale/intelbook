"""ib_jobs: the work queue (PLAN.md §18.3, §20.5).

Claimed by the worker with FOR UPDATE SKIP LOCKED, retried with backoff. ib_app gets SELECT,
INSERT and UPDATE, never DELETE, with row-level security as on every ib_ table.

Revision ID: 0008
Revises: 0007
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ib_jobs"
FOREIGN_ROLES = ("anon", "authenticated", "service_role")


def upgrade() -> None:
    op.create_table(
        TABLE,
        sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                  nullable=False),
        sa.Column("job_type", sa.Text(), nullable=False),
        sa.Column("payload", pg.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("locked_by", sa.Text()),
        sa.Column("locked_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("status IN ('queued','running','done','failed')",
                           name="ck_ib_jobs_status"),
        sa.CheckConstraint("attempts >= 0", name="ck_ib_jobs_attempts"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_jobs"),
    )  # fmt: skip
    op.create_index("ix_ib_jobs_status_run_after", TABLE, ["status", "run_after"])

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
    op.drop_table(TABLE)  # its index, grants and policy go with it
