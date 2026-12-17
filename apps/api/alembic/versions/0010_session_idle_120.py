"""Raise the session idle timeout from 30 to 120 minutes (owner decision, 17-Dec-2026).

Only a value still at the old default is changed: an Admin's own choice is kept. The 12-hour
absolute session limit is unchanged.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-17
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        "UPDATE ib_settings SET value = '120'::jsonb"
        " WHERE key = 'idle_timeout_minutes' AND value = '30'::jsonb"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE ib_settings SET value = '30'::jsonb"
        " WHERE key = 'idle_timeout_minutes' AND value = '120'::jsonb"
    )
