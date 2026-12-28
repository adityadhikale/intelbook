"""Prices, exchange rates, benchmarks, market holidays and load runs (PLAN.md §13, §18.6).

Also adds the benchmark of a product and links the default benchmark of a client. Seeds the
benchmark list of §13.

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-26
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TABLES = (
    "ib_prices",
    "ib_fx_rates",
    "ib_benchmarks",
    "ib_benchmark_values",
    "ib_market_data_runs",
    "ib_market_holidays",
)
# (name, total return index, currency, publisher)
BENCHMARKS = (
    ("Nifty 50 TRI", True, "INR", "Nifty Indices"),
    ("Nifty 500 TRI", True, "INR", "Nifty Indices"),
    ("Nifty Midcap 150 TRI", True, "INR", "Nifty Indices"),
    ("Nifty Smallcap 250 TRI", True, "INR", "Nifty Indices"),
    ("BSE 500 TRI", True, "INR", "BSE"),
    ("Gold (INR)", False, "INR", None),
    ("S&P 500 TR", True, "USD", None),
)
UUID = pg.UUID(as_uuid=True)
MOMENT = sa.DateTime(timezone=True)


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], name=f"fk_{table}_{column}_{target}")


def _check(table: str, name: str, rule: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(rule, name=op.f(f"ck_{table}_{name}"))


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
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {table} TO ib_app")
    op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ib_app_all ON {table} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
    )


def upgrade() -> None:
    new_id = sa.text("gen_random_uuid()")
    op.create_table(
        "ib_prices",
        sa.Column("instrument_id", UUID, nullable=False),
        sa.Column("price_date", sa.Date(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("close", sa.Numeric(20, 8), nullable=False),
        sa.Column("loaded_at", MOMENT, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("instrument_id", "price_date", "source", name="pk_ib_prices"),
        _fk("ib_prices", "instrument_id", "ib_instruments"),
        _check("ib_prices", "source", "source IN ('nse','bse','amfi','vendor')"),
        _check("ib_prices", "close", "close > 0"),
    )
    op.create_table(
        "ib_fx_rates",
        sa.Column("rate_date", sa.Date(), nullable=False),
        sa.Column("base", sa.Text(), nullable=False),
        sa.Column("quote", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("rate", sa.Numeric(12, 6), nullable=False),
        sa.PrimaryKeyConstraint("rate_date", "base", "quote", "source", name="pk_ib_fx_rates"),
        _check("ib_fx_rates", "rate", "rate > 0"),
        _check("ib_fx_rates", "currencies", "base ~ '^[A-Z]{3}$' AND quote ~ '^[A-Z]{3}$'"),
        _check("ib_fx_rates", "pair", "base <> quote"),
    )
    op.create_table(
        "ib_benchmarks",
        sa.Column("id", UUID, server_default=new_id, nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("is_tri", sa.Boolean(), nullable=False),
        sa.Column("currency", sa.Text(), server_default=sa.text("'INR'"), nullable=False),
        sa.Column("source", sa.Text()),
        sa.Column("created_at", MOMENT, server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID),
        sa.Column("updated_at", MOMENT),
        sa.Column("updated_by", UUID),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", MOMENT),
        sa.Column("deleted_by", UUID),
        sa.Column("deleted_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name="pk_ib_benchmarks"),
        _fk("ib_benchmarks", "created_by", "ib_users"),
        _fk("ib_benchmarks", "updated_by", "ib_users"),
        _fk("ib_benchmarks", "deleted_by", "ib_users"),
        _check("ib_benchmarks", "currency", "currency ~ '^[A-Z]{3}$'"),
    )
    op.create_index(
        "uq_ib_benchmarks_name_live", "ib_benchmarks", ["name"], unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )  # fmt: skip
    op.create_table(
        "ib_benchmark_values",
        sa.Column("benchmark_id", UUID, nullable=False),
        sa.Column("value_date", sa.Date(), nullable=False),
        sa.Column("value", sa.Numeric(20, 6), nullable=False),
        sa.PrimaryKeyConstraint("benchmark_id", "value_date", name="pk_ib_benchmark_values"),
        _fk("ib_benchmark_values", "benchmark_id", "ib_benchmarks"),
        _check("ib_benchmark_values", "value", "value > 0"),
    )
    op.create_table(
        "ib_market_data_runs",
        sa.Column("id", UUID, server_default=new_id, nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("for_date", sa.Date()),
        sa.Column("started_at", MOMENT, server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", MOMENT),
        sa.Column("status", sa.Text(), server_default=sa.text("'running'"), nullable=False),
        sa.Column("rows_loaded", sa.Integer()),
        sa.Column("error", sa.Text()),
        sa.Column("started_by", UUID),
        sa.PrimaryKeyConstraint("id", name="pk_ib_market_data_runs"),
        _fk("ib_market_data_runs", "started_by", "ib_users"),
        _check(
            "ib_market_data_runs", "source",
            "source IN ('nse','bse','amfi','fbil','benchmarks','holidays')",
        ),
        _check("ib_market_data_runs", "status", "status IN ('running','ok','failed')"),
    )  # fmt: skip
    op.create_index("ix_ib_market_data_runs_started_at", "ib_market_data_runs", ["started_at"])
    op.create_index(
        "ix_ib_market_data_runs_source_for_date", "ib_market_data_runs", ["source", "for_date"]
    )
    op.create_table(
        "ib_market_holidays",
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("exchange", sa.Text(), server_default=sa.text("'NSE'"), nullable=False),
        sa.Column("description", sa.Text()),
        sa.PrimaryKeyConstraint("holiday_date", name="pk_ib_market_holidays"),
    )
    for table in TABLES:
        _protect(table)

    names = sa.table(
        "ib_benchmarks",
        sa.column("name", sa.Text()), sa.column("is_tri", sa.Boolean()),
        sa.column("currency", sa.Text()), sa.column("source", sa.Text()),
    )  # fmt: skip
    op.bulk_insert(
        names,
        [dict(zip(("name", "is_tri", "currency", "source"), b, strict=True)) for b in BENCHMARKS],
    )

    op.create_foreign_key(
        "fk_ib_clients_default_benchmark_id_ib_benchmarks",
        "ib_clients", "ib_benchmarks", ["default_benchmark_id"], ["id"],
    )  # fmt: skip
    op.add_column("ib_products", sa.Column("benchmark_id", UUID))
    op.create_foreign_key(
        "fk_ib_products_benchmark_id_ib_benchmarks",
        "ib_products", "ib_benchmarks", ["benchmark_id"], ["id"],
    )  # fmt: skip


def downgrade() -> None:
    op.drop_constraint("fk_ib_products_benchmark_id_ib_benchmarks", "ib_products")
    op.drop_column("ib_products", "benchmark_id")
    op.drop_constraint("fk_ib_clients_default_benchmark_id_ib_benchmarks", "ib_clients")
    # The benchmarks it points to are dropped next, and come back with new ids.
    op.execute("UPDATE ib_clients SET default_benchmark_id = NULL")
    for table in ("ib_benchmark_values", "ib_benchmarks", "ib_prices", "ib_fx_rates",
                  "ib_market_data_runs", "ib_market_holidays"):  # fmt: skip
        op.drop_table(table)
