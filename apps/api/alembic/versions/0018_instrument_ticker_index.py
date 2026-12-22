"""A plain index on instruments.ticker (PLAN.md §18.4), where a ticker is set.

The Global & Offshore sheet names an instrument by ticker, and the upload matcher and the
instrument search look a ticker up exactly. NSE symbol, BSE code and AMFI code already had an
index; the ticker did not.

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-22
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "ix_ib_instruments_ticker",
        "ib_instruments",
        ["ticker"],
        postgresql_where="ticker IS NOT NULL",
    )


def downgrade() -> None:
    op.drop_index("ix_ib_instruments_ticker", table_name="ib_instruments")
