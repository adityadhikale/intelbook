"""Daily account values and the store of calculated returns (PLAN.md §12.5, §18.9).

Both tables are calculated and can be worked out again at any time, so they are the only ones in
which ib_app may delete rows. Also marks the prices that fell sharply (§12.1), so that a page does
not read the whole price history to find a split.

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-28
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
UUID = pg.UUID(as_uuid=True)
MONEY = sa.Numeric(20, 4)


def _protect(table: str) -> None:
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
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON {table} TO ib_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ib_app_all ON {table} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
    )


def upgrade() -> None:
    op.create_table(
        "ib_valuation_daily",
        sa.Column("account_id", UUID, nullable=False),
        sa.Column("val_date", sa.Date(), nullable=False),
        sa.Column("market_value_inr", MONEY, nullable=False),
        sa.Column("invested_inr", MONEY),
        sa.Column("advised_value_inr", MONEY, nullable=False),
        sa.Column("advised_invested_inr", MONEY),
        sa.Column("net_flow_inr", MONEY),
        sa.Column("priced_value_inr", MONEY, nullable=False),
        sa.Column("entered_value_inr", MONEY, nullable=False),
        sa.Column("stale_price_count", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("account_id", "val_date", name="pk_ib_valuation_daily"),
        sa.ForeignKeyConstraint(
            ["account_id"], ["ib_accounts.id"], name="fk_ib_valuation_daily_account_id_ib_accounts"
        ),
    )
    op.create_table(
        "ib_performance_cache",
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", UUID, nullable=False),
        sa.Column("period_code", sa.Text(), nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("method", sa.Text(), nullable=False),
        sa.Column("basis", sa.Text(), nullable=False),
        sa.Column("value", sa.Numeric(12, 8)),
        sa.Column("benchmark_value", sa.Numeric(12, 8)),
        sa.Column("data_quality", sa.Text(), nullable=False),
        sa.Column(
            "computed_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint(
            "entity_type", "entity_id", "period_code", "as_of_date", "method", "basis",
            name="pk_ib_performance_cache",
        ),
        sa.CheckConstraint(
            "basis IN ('gross','net')", name=op.f("ck_ib_performance_cache_basis")
        ),
        sa.CheckConstraint(
            "data_quality IN ('exact','estimated','insufficient')",
            name=op.f("ck_ib_performance_cache_data_quality"),
        ),
    )  # fmt: skip
    for table in ("ib_valuation_daily", "ib_performance_cache"):
        _protect(table)

    op.add_column("ib_prices", sa.Column("fell_from", sa.Date()))
    op.execute(
        """
        UPDATE ib_prices p SET fell_from = s.before_day
        FROM (
            SELECT instrument_id, source, price_date, close,
                lag(close) OVER w AS before, lag(price_date) OVER w AS before_day
            FROM ib_prices WINDOW w AS (PARTITION BY instrument_id, source ORDER BY price_date)
        ) s
        WHERE s.instrument_id = p.instrument_id AND s.source = p.source
            AND s.price_date = p.price_date AND s.close < s.before * 0.80
        """
    )
    op.create_index(
        "ix_ib_prices_fell", "ib_prices", ["instrument_id", "price_date"],
        postgresql_where=sa.text("fell_from IS NOT NULL"),
    )  # fmt: skip


def downgrade() -> None:
    op.drop_index("ix_ib_prices_fell", "ib_prices")
    op.drop_column("ib_prices", "fell_from")
    op.drop_table("ib_performance_cache")
    op.drop_table("ib_valuation_daily")
