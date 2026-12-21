"""Advisory content tables (PLAN.md §18.8): review notes, action items, allocation plans and
their lines, data requests and reconciliation notes.

Written by the upload commit (week 6) and, later, by portal edits. ib_app gets SELECT, INSERT and
UPDATE, never DELETE, with row-level security as on every ib_ table. An allocation plan is
versioned: the same plan name and date makes version n+1 and the old one becomes superseded, so
the live-name uniqueness in §18.8 applies to the versions not yet superseded.

Revision ID: 0016
Revises: 0015
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
PRIORITIES = ("high", "medium", "low")
REVIEW_STATUSES = ("open", "discussed", "actioned", "closed")
ACTION_STATUSES = ("not_started", "in_progress", "done", "dropped")
REQUEST_STATUSES = ("open", "pending_client", "received", "closed")
PLAN_STATUSES = ("draft", "active", "superseded")
LINE_STATUSES = ("planned", "in_progress", "deployed", "dropped")
LINE_TYPES = ("new_money", "switch", "rebalance", "hold")
TABLES = (
    "ib_review_notes", "ib_action_items", "ib_allocation_plans", "ib_allocation_plan_lines",
    "ib_data_requests", "ib_reconciliation_notes",
)  # fmt: skip


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({','.join(repr(v) for v in values)})"


def _secure(table: str) -> None:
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


def _id() -> sa.Column:
    return sa.Column("id", pg.UUID(as_uuid=True), server_default=sa.text("gen_random_uuid()"),
                     nullable=False)  # fmt: skip


def _uuid(name: str, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, pg.UUID(as_uuid=True), nullable=nullable)


def _num(name: str, precision: int = 20, scale: int = 4, *, nullable: bool = True) -> sa.Column:
    return sa.Column(name, sa.Numeric(precision, scale), nullable=nullable)


def _std(table: str) -> list[sa.schema.SchemaItem]:
    """The standard columns (§18.1) and their foreign keys."""
    return [
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        _uuid("created_by"),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        _uuid("updated_by"),
        sa.Column("is_deleted", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
        _uuid("deleted_by"),
        sa.Column("deleted_reason", sa.Text()),
        *[
            sa.ForeignKeyConstraint([c], ["ib_users.id"], name=f"fk_{table}_{c}_ib_users")
            for c in ("created_by", "updated_by", "deleted_by")
        ],
    ]


def _fk(table: str, column: str, target: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [f"{target}.id"], name=f"fk_{table}_{column}_{target}")


def _client(table: str) -> list[sa.schema.SchemaItem]:
    return [_uuid("client_id", nullable=False), _fk(table, "client_id", "ib_clients")]


def _from_upload(table: str) -> list[sa.schema.SchemaItem]:
    return [_uuid("upload_id"), _fk(table, "upload_id", "ib_uploads")]


def upgrade() -> None:
    op.create_table(
        "ib_review_notes",
        _id(),
        *_client("ib_review_notes"),
        sa.Column("theme", sa.Text(), nullable=False),
        sa.Column("scope", sa.Text()),
        sa.Column("observation", sa.Text()),
        sa.Column("direction", sa.Text()),
        sa.Column("priority", sa.Text()),
        sa.Column("meeting_date", sa.Date()),
        sa.Column("next_review_date", sa.Date()),
        sa.Column("status", sa.Text(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("attachments", pg.JSONB()),
        *_from_upload("ib_review_notes"),
        *_std("ib_review_notes"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_review_notes"),
        sa.CheckConstraint(
            f"priority IS NULL OR {_in('priority', PRIORITIES)}", name="ck_ib_review_notes_priority"
        ),
        sa.CheckConstraint(_in("status", REVIEW_STATUSES), name="ck_ib_review_notes_status"),
    )
    op.create_index(
        "ix_ib_review_notes_client_id",
        "ib_review_notes",
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )

    op.create_table(
        "ib_action_items",
        _id(),
        *_client("ib_action_items"),
        _uuid("review_note_id"),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("detail", sa.Text()),
        _uuid("owner_user_id"),
        sa.Column("owner_text", sa.Text()),
        sa.Column("timing", sa.Text()),
        sa.Column("due_date", sa.Date()),
        sa.Column("priority", sa.Text()),
        sa.Column("status", sa.Text(), server_default=sa.text("'not_started'"), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True)),
        *_from_upload("ib_action_items"),
        *_std("ib_action_items"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_action_items"),
        _fk("ib_action_items", "review_note_id", "ib_review_notes"),
        _fk("ib_action_items", "owner_user_id", "ib_users"),
        sa.CheckConstraint(
            f"priority IS NULL OR {_in('priority', PRIORITIES)}", name="ck_ib_action_items_priority"
        ),
        sa.CheckConstraint(_in("status", ACTION_STATUSES), name="ck_ib_action_items_status"),
    )
    op.create_index(
        "ix_ib_action_items_client_id",
        "ib_action_items",
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )

    op.create_table(
        "ib_allocation_plans",
        _id(),
        *_client("ib_allocation_plans"),
        sa.Column("plan_name", sa.Text(), nullable=False),
        sa.Column("plan_date", sa.Date(), nullable=False),
        sa.Column("version_num", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("status", sa.Text(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("notes", sa.Text()),
        *_from_upload("ib_allocation_plans"),
        *_std("ib_allocation_plans"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_allocation_plans"),
        sa.CheckConstraint(_in("status", PLAN_STATUSES), name="ck_ib_allocation_plans_status"),
        sa.CheckConstraint("version_num >= 1", name="ck_ib_allocation_plans_version_num"),
        sa.UniqueConstraint(
            "client_id",
            "plan_name",
            "plan_date",
            "version_num",
            name="uq_ib_allocation_plans_version",
        ),
    )
    op.create_index(
        "uq_ib_allocation_plans_live",
        "ib_allocation_plans",
        ["client_id", "plan_name", "plan_date"],
        unique=True,
        postgresql_where=sa.text("is_deleted = false AND status <> 'superseded'"),
    )

    op.create_table(
        "ib_allocation_plan_lines",
        _id(),
        _uuid("plan_id", nullable=False),
        _uuid("product_id"),
        sa.Column("asset_class", sa.Text()),
        _uuid("holder_id"),
        _uuid("account_id"),
        _num("target_amount_inr"),
        _num("target_pct", 9, 6),
        _num("expected_return_pct", 9, 6),
        sa.Column("line_type", sa.Text()),
        sa.Column("deployment_timeline", sa.Text()),
        sa.Column("deploy_by_date", sa.Date()),
        sa.Column("status", sa.Text(), server_default=sa.text("'planned'"), nullable=False),
        sa.Column("notes", sa.Text()),
        *_std("ib_allocation_plan_lines"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_allocation_plan_lines"),
        _fk("ib_allocation_plan_lines", "plan_id", "ib_allocation_plans"),
        _fk("ib_allocation_plan_lines", "product_id", "ib_products"),
        _fk("ib_allocation_plan_lines", "holder_id", "ib_holders"),
        _fk("ib_allocation_plan_lines", "account_id", "ib_accounts"),
        sa.CheckConstraint(
            "(product_id IS NULL) <> (asset_class IS NULL)",
            name="ck_ib_allocation_plan_lines_target",
        ),
        sa.CheckConstraint(
            f"line_type IS NULL OR {_in('line_type', LINE_TYPES)}",
            name="ck_ib_allocation_plan_lines_line_type",
        ),
        sa.CheckConstraint(_in("status", LINE_STATUSES), name="ck_ib_allocation_plan_lines_status"),
        sa.CheckConstraint(
            "target_amount_inr IS NOT NULL OR target_pct IS NOT NULL",
            name="ck_ib_allocation_plan_lines_amount_or_pct",
        ),
    )
    op.create_index("ix_ib_allocation_plan_lines_plan_id", "ib_allocation_plan_lines", ["plan_id"])

    op.create_table(
        "ib_data_requests",
        _id(),
        *_client("ib_data_requests"),
        sa.Column("item", sa.Text(), nullable=False),
        sa.Column("requested_on", sa.Date()),
        sa.Column("due_date", sa.Date()),
        sa.Column("status", sa.Text(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("resolved_on", sa.Date()),
        *_from_upload("ib_data_requests"),
        *_std("ib_data_requests"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_data_requests"),
        sa.CheckConstraint(_in("status", REQUEST_STATUSES), name="ck_ib_data_requests_status"),
    )
    op.create_index(
        "ix_ib_data_requests_client_id",
        "ib_data_requests",
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )

    op.create_table(
        "ib_reconciliation_notes",
        _id(),
        *_client("ib_reconciliation_notes"),
        _uuid("account_id"),
        sa.Column("topic", sa.Text(), nullable=False),
        sa.Column("related_sheet", sa.Text()),
        sa.Column("discrepancy_type", sa.Text()),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column("resolution", sa.Text()),
        sa.Column("resolved_at", sa.DateTime(timezone=True)),
        *_from_upload("ib_reconciliation_notes"),
        *_std("ib_reconciliation_notes"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_reconciliation_notes"),
        _fk("ib_reconciliation_notes", "account_id", "ib_accounts"),
    )
    op.create_index(
        "ix_ib_reconciliation_notes_client_id",
        "ib_reconciliation_notes",
        ["client_id"],
        postgresql_where=sa.text("is_deleted = false"),
    )

    for table in TABLES:
        _secure(table)


def downgrade() -> None:
    for table in reversed(TABLES):
        op.drop_table(table)  # its indexes, grants and policy go with it
