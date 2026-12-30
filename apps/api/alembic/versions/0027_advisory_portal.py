"""Firm views, the fund house of an instrument, concentration limits, and one active plan per
name (PLAN.md M7, §18.8, §31 item 8).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TABLE = "ib_firm_views"
UUID = pg.UUID(as_uuid=True)
MOMENT = sa.DateTime(timezone=True)
LIMITS = {
    "single_stock_limit_pct": "Warn when one stock is more than this share of a client's holdings",
    "sector_limit_pct": "Warn when one sector is more than this share of a client's holdings",
    "fund_house_limit_pct": "Warn when one fund house is more than this share of a client's "
    "holdings",
}


def _fk(column: str, target: str, **options: object) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        [column], [f"{target}.id"], name=f"fk_{TABLE}_{column}_{target}",
        **options,  # type: ignore[arg-type]
    )  # fmt: skip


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
    op.create_table(
        TABLE,
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("instrument_id", UUID, nullable=False),
        sa.Column("view", sa.Text(), nullable=False),
        sa.Column("conviction", sa.Text()),
        sa.Column("target_price", sa.Numeric(20, 4)),
        sa.Column("rationale", sa.Text()),
        sa.Column("tags", pg.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("expires_on", sa.Date()),
        sa.Column("superseded_by", UUID),
        sa.Column("created_at", MOMENT, server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID),
        sa.Column("updated_at", MOMENT),
        sa.Column("updated_by", UUID),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", MOMENT),
        sa.Column("deleted_by", UUID),
        sa.Column("deleted_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name=f"pk_{TABLE}"),
        _fk("instrument_id", "ib_instruments"),
        _fk("superseded_by", TABLE, deferrable=True, initially="DEFERRED"),
        _fk("created_by", "ib_users"),
        _fk("updated_by", "ib_users"),
        _fk("deleted_by", "ib_users"),
        sa.CheckConstraint(
            "view IN ('buy','accumulate','hold','reduce','sell','watch','avoid')",
            name=op.f(f"ck_{TABLE}_view"),
        ),
        sa.CheckConstraint(
            "conviction IN ('high','medium','low')", name=op.f(f"ck_{TABLE}_conviction")
        ),
        sa.CheckConstraint("target_price > 0", name=op.f(f"ck_{TABLE}_target_price")),
        sa.CheckConstraint("expires_on >= effective_from", name=op.f(f"ck_{TABLE}_expires_on")),
        sa.CheckConstraint(
            "superseded_by IS DISTINCT FROM id", name=op.f(f"ck_{TABLE}_superseded_self")
        ),
    )
    op.create_index(
        "uq_ib_firm_views_current", TABLE, ["instrument_id"], unique=True,
        postgresql_where=sa.text("is_deleted = false AND superseded_by IS NULL"),
    )  # fmt: skip
    _protect(TABLE)

    op.add_column("ib_instruments", sa.Column("fund_house", sa.Text()))

    for key, description in LIMITS.items():
        text = description.replace("'", "''")
        op.execute(
            f"INSERT INTO ib_settings (key, value, description) "
            f"VALUES ('{key}', '0'::jsonb, '{text}') ON CONFLICT (key) DO NOTHING"
        )

    # One active plan per client and plan name: the newest date stays, the earlier ones are
    # marked superseded (M7). Drafts are left alone.
    op.execute(
        r"""
        WITH ranked AS (
            SELECT id, row_number() OVER (
                PARTITION BY client_id, lower(regexp_replace(btrim(plan_name), '\s+', ' ', 'g'))
                ORDER BY plan_date DESC, version_num DESC, created_at DESC
            ) AS n
            FROM ib_allocation_plans
            WHERE is_deleted = false AND status = 'active'
        ), replaced AS (
            UPDATE ib_allocation_plans p SET status = 'superseded', updated_at = now()
            FROM ranked WHERE ranked.id = p.id AND ranked.n > 1
            RETURNING p.client_id
        )
        UPDATE ib_clients SET data_version = data_version + 1
        WHERE id IN (SELECT client_id FROM replaced)
        """
    )


def downgrade() -> None:
    """The plans that were marked superseded stay so: which ones they were is not kept."""
    keys = ", ".join(f"'{key}'" for key in LIMITS)
    op.execute(f"DELETE FROM ib_settings WHERE key IN ({keys})")
    op.drop_column("ib_instruments", "fund_house")
    op.drop_table(TABLE)
