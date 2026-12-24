"""Client reports (PLAN.md M10, §18.9): the archive of generated PDF and Excel files.

One row per file. The files themselves are in the file store under ib-reports.

Revision ID: 0020
Revises: 0019
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0020"
down_revision: str | None = "0019"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TABLE = "ib_reports"


def _user(column: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], ["ib_users.id"], name=f"fk_{TABLE}_{column}_ib_users")


def upgrade() -> None:
    uuid_type = pg.UUID(as_uuid=True)
    moment = sa.DateTime(timezone=True)
    op.create_table(
        TABLE,
        sa.Column("id", uuid_type, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("client_id", uuid_type, nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("sections", pg.JSONB(), nullable=False),
        sa.Column("format", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("is_draft", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("storage_path", sa.Text()),
        sa.Column("file_hash", sa.CHAR(64)),
        sa.Column("file_size", sa.Integer()),
        sa.Column("failure_detail", sa.Text()),
        sa.Column("generated_by", uuid_type, nullable=False),
        sa.Column("generated_at", moment),
        sa.Column("created_at", moment, server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", uuid_type),
        sa.Column("updated_at", moment),
        sa.Column("updated_by", uuid_type),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", moment),
        sa.Column("deleted_by", uuid_type),
        sa.Column("deleted_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name=f"pk_{TABLE}"),
        sa.ForeignKeyConstraint(
            ["client_id"], ["ib_clients.id"], name=f"fk_{TABLE}_client_id_ib_clients"
        ),
        _user("generated_by"),
        _user("created_by"),
        _user("updated_by"),
        _user("deleted_by"),
        sa.CheckConstraint("format IN ('pdf','xlsx')", name=op.f(f"ck_{TABLE}_format")),
        sa.CheckConstraint(
            "status IN ('queued','generating','ready','failed')", name=op.f(f"ck_{TABLE}_status")
        ),
        sa.CheckConstraint(
            "status <> 'ready' OR (storage_path IS NOT NULL AND file_hash IS NOT NULL "
            "AND generated_at IS NOT NULL)",
            name=op.f(f"ck_{TABLE}_ready_has_file"),
        ),
    )
    op.create_index(f"ix_{TABLE}_client_id_created_at", TABLE, ["client_id", "created_at"])
    op.create_index(f"ix_{TABLE}_created_at", TABLE, ["created_at"])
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
