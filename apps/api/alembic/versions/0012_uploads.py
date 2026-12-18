# ruff: noqa: E501
"""ib_uploads and ib_upload_issues (PLAN.md M4, §10, §18.9).

One row per uploaded workbook, and the problems found in it. The original file lives in the
file store; the row keeps its path and SHA-256. ib_app gets SELECT, INSERT and UPDATE, never
DELETE, with row-level security as on every ib_ table. The staged change set (batches and
changes) joins in week 4 with the change-set builder.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-17
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
STATUSES = (
    "uploaded", "processing", "review_required", "committing", "committed", "discarded", "failed",
)  # fmt: skip
LEVELS = ("error", "warning", "decision", "info")


def _in(values: tuple[str, ...]) -> str:
    return ",".join(repr(v) for v in values)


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


def _id() -> sa.Column:
    return sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                     nullable=False)  # fmt: skip


def _count(name: str) -> sa.Column:
    return sa.Column(name, sa.Integer(), server_default=sa.text("0"), nullable=False)


def upgrade() -> None:
    op.create_table(
        "ib_uploads",
        _id(),
        sa.Column("client_id", pg.UUID(as_uuid=True)),
        sa.Column("uploaded_by", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.Column("original_filename", sa.Text()),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("file_size", sa.BigInteger(), nullable=False),
        sa.Column("file_hash", sa.CHAR(64), nullable=False),
        sa.Column("template_version", sa.Text()),
        sa.Column("file_data_version", sa.Integer()),
        sa.Column("processed_against_version", sa.Integer()),
        sa.Column("status", sa.Text(), server_default=sa.text("'uploaded'"), nullable=False),
        sa.Column("stale_override_by", pg.UUID(as_uuid=True)),
        sa.Column("stale_override_reason", sa.Text()),
        _count("row_count"),
        _count("added_count"),
        _count("updated_count"),
        _count("removed_count"),
        _count("missing_count"),
        _count("error_count"),
        _count("warning_count"),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.Column("committed_at", sa.DateTime(timezone=True)),
        sa.Column("discarded_at", sa.DateTime(timezone=True)),
        sa.Column("committed_by", pg.UUID(as_uuid=True)),
        sa.Column("discarded_by", pg.UUID(as_uuid=True)),
        sa.Column("discard_reason", sa.Text()),
        sa.Column("failure_detail", sa.Text()),
        sa.Column("data_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ib_uploads"),
        sa.ForeignKeyConstraint(["client_id"], ["ib_clients.id"], name="fk_ib_uploads_client_id_ib_clients"),
        sa.ForeignKeyConstraint(["uploaded_by"], ["ib_users.id"], name="fk_ib_uploads_uploaded_by_ib_users"),
        sa.ForeignKeyConstraint(["stale_override_by"], ["ib_users.id"], name="fk_ib_uploads_stale_override_by_ib_users"),
        sa.ForeignKeyConstraint(["committed_by"], ["ib_users.id"], name="fk_ib_uploads_committed_by_ib_users"),
        sa.ForeignKeyConstraint(["discarded_by"], ["ib_users.id"], name="fk_ib_uploads_discarded_by_ib_users"),
        sa.CheckConstraint(f"status IN ({_in(STATUSES)})", name="ck_ib_uploads_status"),
        sa.CheckConstraint("file_hash ~ '^[0-9a-f]{64}$'", name="ck_ib_uploads_file_hash"),
        sa.CheckConstraint("file_size >= 0", name="ck_ib_uploads_file_size"),
    )  # fmt: skip
    op.create_index(
        "ix_ib_uploads_client_id_uploaded_at", "ib_uploads", ["client_id", "uploaded_at"]
    )
    op.create_index("ix_ib_uploads_file_hash", "ib_uploads", ["file_hash"])
    op.create_index("ix_ib_uploads_status", "ib_uploads", ["status"])
    _secure("ib_uploads")

    op.create_table(
        "ib_upload_issues",
        _id(),
        sa.Column("upload_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("sheet_name", sa.Text()),
        sa.Column("row_number", sa.Integer()),
        sa.Column("column_name", sa.Text()),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("acknowledged_by", pg.UUID(as_uuid=True)),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(),
                  nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ib_upload_issues"),
        sa.ForeignKeyConstraint(["upload_id"], ["ib_uploads.id"], name="fk_ib_upload_issues_upload_id_ib_uploads"),
        sa.ForeignKeyConstraint(["acknowledged_by"], ["ib_users.id"], name="fk_ib_upload_issues_acknowledged_by_ib_users"),
        sa.CheckConstraint(f"level IN ({_in(LEVELS)})", name="ck_ib_upload_issues_level"),
    )  # fmt: skip
    op.create_index("ix_ib_upload_issues_upload_id", "ib_upload_issues", ["upload_id"])
    _secure("ib_upload_issues")


def downgrade() -> None:
    op.drop_table("ib_upload_issues")
    op.drop_table("ib_uploads")
