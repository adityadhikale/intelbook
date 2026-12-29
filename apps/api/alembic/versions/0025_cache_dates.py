"""What a stored return covers and how far to trust it (PLAN.md §12.5).

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-29
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "ib_performance_cache"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("start_date", sa.Date()))
    op.add_column(TABLE, sa.Column("end_date", sa.Date()))
    for name in ("partial", "large_flow", "guessed_flows"):
        op.add_column(
            TABLE, sa.Column(name, sa.Boolean(), server_default=sa.false(), nullable=False)
        )


def downgrade() -> None:
    for name in ("guessed_flows", "large_flow", "partial", "end_date", "start_date"):
        op.drop_column(TABLE, name)
