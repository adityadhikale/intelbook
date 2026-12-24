"""Two upload indexes that a database migrated early may lack (PLAN.md §18.9, §25.1).

Migration 0013 creates both, but they were added to it after the dev database had run it. The
review screen filters the changes by upload, sheet and type, and issues point at a change.
Where they exist this does nothing.

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_ib_upload_changes_upload_id_sheet_name_change_type",
        "ib_upload_changes",
        ["upload_id", "sheet_name", "change_type"],
        if_not_exists=True,
    )
    op.create_index(
        "ix_ib_upload_issues_change_id", "ib_upload_issues", ["change_id"], if_not_exists=True
    )


def downgrade() -> None:
    """Nothing: both belong to migration 0013, whose own downgrade removes them."""
