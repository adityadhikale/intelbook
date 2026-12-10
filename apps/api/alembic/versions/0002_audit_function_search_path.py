"""Pin the search_path of deny_audit_mutation().

A function with a caller-controlled search_path can be steered to other objects. The trigger
function uses no unqualified names, so an empty search_path is safe (Supabase lint 0011).

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-10
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER FUNCTION deny_audit_mutation() SET search_path = ''")


def downgrade() -> None:
    op.execute("ALTER FUNCTION deny_audit_mutation() RESET search_path")
