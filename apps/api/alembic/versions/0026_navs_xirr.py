"""A product's NAV history, and XIRR with a stored return (PLAN.md §12.5, §18.6).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
TABLE = "ib_product_navs"
UUID = pg.UUID(as_uuid=True)
MOMENT = sa.DateTime(timezone=True)


def _fk(column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], name=f"fk_{TABLE}_{column}_{target}")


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
    op.add_column("ib_performance_cache", sa.Column("xirr", sa.Numeric(12, 8)))
    op.create_table(
        TABLE,
        sa.Column("id", UUID, server_default=sa.text("gen_random_uuid()"), nullable=False),
        sa.Column("product_id", UUID, nullable=False),
        sa.Column("nav_date", sa.Date(), nullable=False),
        sa.Column("nav", sa.Numeric(20, 8), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("created_at", MOMENT, server_default=sa.func.now(), nullable=False),
        sa.Column("created_by", UUID),
        sa.Column("updated_at", MOMENT),
        sa.Column("updated_by", UUID),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", MOMENT),
        sa.Column("deleted_by", UUID),
        sa.Column("deleted_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name=f"pk_{TABLE}"),
        _fk("product_id", "ib_products"),
        _fk("created_by", "ib_users"),
        _fk("updated_by", "ib_users"),
        _fk("deleted_by", "ib_users"),
        sa.CheckConstraint("nav > 0", name=op.f(f"ck_{TABLE}_nav")),
    )
    op.create_index(
        f"uq_{TABLE}_product_date_live", TABLE, ["product_id", "nav_date"], unique=True,
        postgresql_where=sa.text("is_deleted = false"),
    )  # fmt: skip
    _protect(TABLE)


def downgrade() -> None:
    op.drop_table(TABLE)
    op.drop_column("ib_performance_cache", "xirr")
