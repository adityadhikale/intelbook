# ruff: noqa: E501
"""Holdings tables and the staged change set (PLAN.md §10.5, §18.5, §18.9).

ib_snapshots, ib_holding_lines, ib_pms_statement_summaries and ib_cash_flows hold what a
committed upload writes (the commit itself is week 5; until then they stay empty and the change-set
builder compares against them). ib_upload_batches and ib_upload_changes hold the staged change
set: nothing reaches a business table before commit. ib_upload_issues gains change_id so an issue
can point at the row it is about. ib_app gets SELECT, INSERT and UPDATE, never DELETE, with
row-level security as on every ib_ table.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FOREIGN_ROLES = ("anon", "authenticated", "service_role")
SNAPSHOT_STATUSES = ("current", "superseded", "rolled_back")
SNAPSHOT_SOURCES = ("template", "portal", "migration", "statement")
MATCH_METHODS = ("isin", "code", "alias", "fuzzy", "manual", "created")
FLOW_TYPES = ("deposit", "withdrawal", "fee", "dividend", "distribution", "interest", "tax")
FLOW_SOURCES = ("template", "portal", "transaction")
CHANGE_TYPES = ("added", "updated", "unchanged", "removed", "missing")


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


def upgrade() -> None:
    # --- snapshots and their lines ---------------------------------------------------------
    op.create_table(
        "ib_snapshots",
        _id(),
        _uuid("account_id", nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        sa.Column("version_num", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        _uuid("upload_id"),
        _uuid("supersedes_id"),
        sa.Column("edit_reason", sa.Text()),
        _num("invested_inr"),
        _num("market_value_inr"),
        sa.Column("line_count", sa.Integer()),
        _uuid("committed_by"),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=False),
        *_std("ib_snapshots"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_snapshots"),
        _fk("ib_snapshots", "account_id", "ib_accounts"),
        _fk("ib_snapshots", "upload_id", "ib_uploads"),
        _fk("ib_snapshots", "supersedes_id", "ib_snapshots"),
        _fk("ib_snapshots", "committed_by", "ib_users"),
        sa.UniqueConstraint("account_id", "as_of_date", "version_num",
                            name="uq_ib_snapshots_account_id_as_of_date_version_num"),
        sa.CheckConstraint(_in("status", SNAPSHOT_STATUSES), name="ck_ib_snapshots_status"),
        sa.CheckConstraint(_in("source", SNAPSHOT_SOURCES), name="ck_ib_snapshots_source"),
        sa.CheckConstraint("version_num >= 1", name="ck_ib_snapshots_version_num"),
    )  # fmt: skip
    op.create_index(
        "uq_ib_snapshots_current", "ib_snapshots", ["account_id", "as_of_date"], unique=True,
        postgresql_where=sa.text("status = 'current'"),
    )  # fmt: skip
    op.create_index("ix_ib_snapshots_upload_id", "ib_snapshots", ["upload_id"])
    _secure("ib_snapshots")

    op.create_table(
        "ib_holding_lines",
        _id(),
        _uuid("snapshot_id", nullable=False),
        _uuid("instrument_id", nullable=False),
        sa.Column("raw_name", sa.Text()),
        sa.Column("raw_identifier", sa.Text()),
        sa.Column("source_sheet", sa.Text()),
        sa.Column("source_row", sa.Integer()),
        sa.Column("match_method", sa.Text()),
        _num("match_score", 5, 2),
        _num("quantity", 24, 8, nullable=False),
        _num("avg_cost", 20, 8),
        sa.Column("currency", sa.CHAR(3), nullable=False),
        _num("fx_rate", 12, 6, nullable=False),
        _num("invested_native"),
        _num("price_native", 20, 8),
        _num("market_value_native", nullable=False),
        _num("invested_inr"),
        _num("market_value_inr", nullable=False),
        _num("unrealised_pnl_inr"),
        _num("realised_pnl_reported"),
        _num("xirr_reported", 9, 6),
        sa.Column("is_advised", sa.Boolean(), nullable=False),
        sa.Column("source_text", sa.Text()),
        sa.Column("notes", sa.Text()),
        sa.Column("extra", pg.JSONB()),
        *_std("ib_holding_lines"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_holding_lines"),
        _fk("ib_holding_lines", "snapshot_id", "ib_snapshots"),
        _fk("ib_holding_lines", "instrument_id", "ib_instruments"),
        sa.CheckConstraint(
            "match_method IS NULL OR " + _in("match_method", MATCH_METHODS),
            name="ck_ib_holding_lines_match_method",
        ),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_holding_lines_currency"),
        sa.CheckConstraint("fx_rate > 0", name="ck_ib_holding_lines_fx_rate"),
    )  # fmt: skip
    op.execute("ALTER TABLE ib_holding_lines ALTER COLUMN fx_rate SET DEFAULT 1")
    op.create_index("ix_ib_holding_lines_snapshot_id", "ib_holding_lines", ["snapshot_id"])
    op.create_index("ix_ib_holding_lines_instrument_id", "ib_holding_lines", ["instrument_id"])
    _secure("ib_holding_lines")

    # --- PMS summaries and cash flows ------------------------------------------------------
    op.create_table(
        "ib_pms_statement_summaries",
        _id(),
        _uuid("account_id", nullable=False),
        sa.Column("as_of_date", sa.Date(), nullable=False),
        _uuid("product_id"),
        _num("equity_cost"),
        _num("equity_value"),
        _num("cash_balance"),
        _num("payables"),
        _num("total_value", nullable=False),
        _num("realised_gain_reported"),
        _num("income_reported"),
        _num("return_reported", 9, 6),
        sa.Column("return_period_text", sa.Text()),
        sa.Column("source_text", sa.Text()),
        _uuid("upload_id"),
        *_std("ib_pms_statement_summaries"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_pms_statement_summaries"),
        _fk("ib_pms_statement_summaries", "account_id", "ib_accounts"),
        _fk("ib_pms_statement_summaries", "product_id", "ib_products"),
        _fk("ib_pms_statement_summaries", "upload_id", "ib_uploads"),
    )  # fmt: skip
    op.create_index(
        "uq_ib_pms_statement_summaries_account_id_as_of_date", "ib_pms_statement_summaries",
        ["account_id", "as_of_date"], unique=True, postgresql_where=sa.text("is_deleted = false"),
    )  # fmt: skip
    _secure("ib_pms_statement_summaries")

    op.create_table(
        "ib_cash_flows",
        _id(),
        _uuid("account_id", nullable=False),
        sa.Column("flow_date", sa.Date(), nullable=False),
        sa.Column("flow_type", sa.Text(), nullable=False),
        _num("amount", nullable=False),
        sa.Column("currency", sa.CHAR(3), server_default=sa.text("'INR'"), nullable=False),
        _num("fx_rate", 12, 6),
        _num("amount_inr"),
        sa.Column("is_external", sa.Boolean(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        _uuid("upload_id"),
        sa.Column("notes", sa.Text()),
        *_std("ib_cash_flows"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_cash_flows"),
        _fk("ib_cash_flows", "account_id", "ib_accounts"),
        _fk("ib_cash_flows", "upload_id", "ib_uploads"),
        sa.CheckConstraint(_in("flow_type", FLOW_TYPES), name="ck_ib_cash_flows_flow_type"),
        sa.CheckConstraint(_in("source", FLOW_SOURCES), name="ck_ib_cash_flows_source"),
        sa.CheckConstraint("amount > 0", name="ck_ib_cash_flows_amount"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="ck_ib_cash_flows_currency"),
        sa.CheckConstraint("fx_rate IS NULL OR fx_rate > 0", name="ck_ib_cash_flows_fx_rate"),
    )  # fmt: skip
    op.create_index(
        "ix_ib_cash_flows_account_id_flow_date", "ib_cash_flows", ["account_id", "flow_date"],
        postgresql_where=sa.text("is_deleted = false"),
    )  # fmt: skip
    _secure("ib_cash_flows")

    # --- the staged change set -------------------------------------------------------------
    op.create_table(
        "ib_upload_batches",
        _id(),
        _uuid("upload_id", nullable=False),
        sa.Column("sheet_name", sa.Text(), nullable=False),
        _uuid("account_id"),
        sa.Column("as_of_date", sa.Date()),
        sa.Column("rows_parsed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_matched", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_failed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _num("invested_before"),
        _num("invested_after"),
        _num("value_before"),
        _num("value_after"),
        sa.PrimaryKeyConstraint("id", name="pk_ib_upload_batches"),
        _fk("ib_upload_batches", "upload_id", "ib_uploads"),
        _fk("ib_upload_batches", "account_id", "ib_accounts"),
    )  # fmt: skip
    op.create_index("ix_ib_upload_batches_upload_id", "ib_upload_batches", ["upload_id"])
    _secure("ib_upload_batches")

    op.create_table(
        "ib_upload_changes",
        _id(),
        _uuid("upload_id", nullable=False),
        _uuid("batch_id"),
        sa.Column("sheet_name", sa.Text(), nullable=False),
        sa.Column("row_number", sa.Integer()),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("natural_key", sa.Text()),
        _uuid("target_id"),
        sa.Column("change_type", sa.Text(), nullable=False),
        sa.Column("old_values", pg.JSONB()),
        sa.Column("new_values", pg.JSONB()),
        sa.Column("changed_fields", pg.ARRAY(sa.Text())),
        _uuid("matched_instrument_id"),
        sa.Column("match_method", sa.Text()),
        _num("match_score", 5, 2),
        sa.Column("candidates", pg.JSONB()),
        sa.Column("decision", pg.JSONB()),
        _uuid("decided_by"),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column("apply_missing", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ib_upload_changes"),
        _fk("ib_upload_changes", "upload_id", "ib_uploads"),
        _fk("ib_upload_changes", "batch_id", "ib_upload_batches"),
        _fk("ib_upload_changes", "matched_instrument_id", "ib_instruments"),
        _fk("ib_upload_changes", "decided_by", "ib_users"),
        sa.CheckConstraint(_in("change_type", CHANGE_TYPES), name="ck_ib_upload_changes_change_type"),
        sa.CheckConstraint(
            "match_method IS NULL OR " + _in("match_method", MATCH_METHODS),
            name="ck_ib_upload_changes_match_method",
        ),
    )  # fmt: skip
    op.create_index("ix_ib_upload_changes_upload_id", "ib_upload_changes", ["upload_id"])
    op.create_index("ix_ib_upload_changes_batch_id", "ib_upload_changes", ["batch_id"])
    op.create_index(
        "ix_ib_upload_changes_upload_id_sheet_name_change_type",
        "ib_upload_changes",
        ["upload_id", "sheet_name", "change_type"],
    )
    _secure("ib_upload_changes")

    # An issue can point at the staged change it is about.
    op.add_column("ib_upload_issues", _uuid("change_id"))
    op.create_foreign_key(
        "fk_ib_upload_issues_change_id_ib_upload_changes", "ib_upload_issues", "ib_upload_changes",
        ["change_id"], ["id"],
    )  # fmt: skip
    op.create_index("ix_ib_upload_issues_change_id", "ib_upload_issues", ["change_id"])


def downgrade() -> None:
    op.drop_constraint(
        "fk_ib_upload_issues_change_id_ib_upload_changes", "ib_upload_issues", type_="foreignkey"
    )
    op.drop_column("ib_upload_issues", "change_id")
    for table in (
        "ib_upload_changes",
        "ib_upload_batches",
        "ib_cash_flows",
        "ib_pms_statement_summaries",
        "ib_holding_lines",
        "ib_snapshots",
    ):
        op.drop_table(table)
