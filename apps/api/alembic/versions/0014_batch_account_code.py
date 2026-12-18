"""Account code on the staged batches (PLAN.md §10.3, §10.5).

A batch is one account on one as-of date. The account may not exist yet (the file's Accounts
sheet adds it at commit), so the batch carries the code the file used to name it.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ib_upload_batches", sa.Column("account_code", sa.Text()))


def downgrade() -> None:
    op.drop_column("ib_upload_batches", "account_code")
