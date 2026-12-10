"""MFA replay guard and recent-MFA time.

ib_users.mfa_last_used_step: the last TOTP time step accepted, so a code cannot be used twice.
ib_sessions.mfa_verified_at: when MFA was last confirmed in the session (PLAN.md §22.2).
Agreed with the product owner as additions to the §18.3 schema.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("ib_users", sa.Column("mfa_last_used_step", sa.BigInteger()))
    op.add_column("ib_sessions", sa.Column("mfa_verified_at", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("ib_sessions", "mfa_verified_at")
    op.drop_column("ib_users", "mfa_last_used_step")
