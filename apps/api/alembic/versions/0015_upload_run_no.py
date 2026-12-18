"""A run number on uploads and what they produce (PLAN.md §10.2, §10.3).

Re-running the checks on the same file (after instrument decisions, or when asked) produces a
new set of issues, batches and changes. ib_app cannot delete, so each pass is a run: the upload
says which run is current and every issue, batch and change carries the run it came from.
Decisions and acknowledgements are copied forward into the new run.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLES = ("ib_uploads", "ib_upload_issues", "ib_upload_batches", "ib_upload_changes")


def upgrade() -> None:
    for table in TABLES:
        op.add_column(
            table, sa.Column("run_no", sa.Integer(), server_default=sa.text("1"), nullable=False)
        )
    op.create_check_constraint("ck_ib_uploads_run_no", "ib_uploads", "run_no >= 1")
    for table in TABLES[1:]:
        op.create_index(f"ix_{table}_upload_id_run_no", table, ["upload_id", "run_no"])


def downgrade() -> None:
    for table in TABLES[1:]:
        op.drop_index(f"ix_{table}_upload_id_run_no", table_name=table)
    op.drop_constraint("ck_ib_uploads_run_no", "ib_uploads", type_="check")
    for table in TABLES:
        op.drop_column(table, "run_no")
