"""Client views (PLAN.md §18.8): CREST's view on an instrument for one client, which overrides
the firm view for that client.

A view is never edited in place. A new view for the same client and instrument becomes the
current one and the old row points to it in `superseded_by`, so the history is kept. At most one
live, unsuperseded view exists per client and instrument. ib_app gets SELECT, INSERT and UPDATE,
never DELETE, with row-level security as on every ib_ table.

Revision ID: 0017
Revises: 0016
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
VIEWS = ("buy", "accumulate", "hold", "reduce", "sell", "watch", "avoid")
TABLE = "ib_client_views"


def upgrade() -> None:
    def uuid_col(name: str, *, nullable: bool = True) -> sa.Column:
        return sa.Column(name, pg.UUID(as_uuid=True), nullable=nullable)

    op.create_table(
        TABLE,
        sa.Column(
            "id",
            pg.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        uuid_col("client_id", nullable=False),
        uuid_col("instrument_id", nullable=False),
        sa.Column("view", sa.Text(), nullable=False),
        sa.Column("rationale", sa.Text()),
        sa.Column("effective_from", sa.Date(), nullable=False),
        uuid_col("superseded_by"),
        uuid_col("upload_id"),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        uuid_col("created_by"),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        uuid_col("updated_by"),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        uuid_col("deleted_by"),
        sa.Column("deleted_reason", sa.Text()),
        sa.PrimaryKeyConstraint("id", name="pk_ib_client_views"),
        sa.ForeignKeyConstraint(
            ["client_id"], ["ib_clients.id"], name="fk_ib_client_views_client_id_ib_clients"
        ),
        sa.ForeignKeyConstraint(
            ["instrument_id"],
            ["ib_instruments.id"],
            name="fk_ib_client_views_instrument_id_ib_instruments",
        ),
        # Deferred: a view is marked superseded just before its replacement is inserted.
        sa.ForeignKeyConstraint(
            ["superseded_by"],
            ["ib_client_views.id"],
            name="fk_ib_client_views_superseded_by_ib_client_views",
            deferrable=True,
            initially="DEFERRED",
        ),
        sa.ForeignKeyConstraint(
            ["upload_id"], ["ib_uploads.id"], name="fk_ib_client_views_upload_id_ib_uploads"
        ),
        *[
            sa.ForeignKeyConstraint([c], ["ib_users.id"], name=f"fk_ib_client_views_{c}_ib_users")
            for c in ("created_by", "updated_by", "deleted_by")
        ],
        sa.CheckConstraint(
            f"view IN ({','.join(repr(v) for v in VIEWS)})", name="ck_ib_client_views_view"
        ),
        sa.CheckConstraint(
            "superseded_by IS DISTINCT FROM id", name="ck_ib_client_views_superseded_self"
        ),
    )
    op.create_index(
        "uq_ib_client_views_current",
        TABLE,
        ["client_id", "instrument_id"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false AND superseded_by IS NULL"),
    )
    op.create_index(
        "ix_ib_client_views_client_id",
        TABLE,
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )
    op.execute(f"REVOKE ALL ON {TABLE} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY{list(FOREIGN_ROLES)!r}::text[] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format('REVOKE ALL ON {TABLE} FROM %I', r);
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute(f"GRANT SELECT, INSERT, UPDATE ON {TABLE} TO ib_app")
    op.execute(f"ALTER TABLE {TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY ib_app_all ON {TABLE} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
    )


def downgrade() -> None:
    op.drop_table(TABLE)  # its indexes, grants and policy go with it
