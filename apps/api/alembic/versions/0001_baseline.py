"""Baseline: ib_users, ib_sessions, ib_audit_log, ib_settings.

Also: append-only audit trigger, row-level security with an ib_app policy, ib_app grants
without DELETE, and the default settings (PLAN.md §18.3, §18.10, §21.0, §22.5, §22.6).

Requires the roles from `python -m app.cli bootstrap-db`. Runs as ib_owner.

Revision ID: 0001
Revises:
Create Date: 2026-12-10
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UUID_DEFAULT = sa.text("gen_random_uuid()")
TABLES = ("ib_users", "ib_sessions", "ib_audit_log", "ib_settings")
# Platform roles that must never see IntelBook tables (they exist on Supabase only).
FOREIGN_ROLES = ("anon", "authenticated", "service_role")

SETTINGS = [
    ("qty_price_tolerance_pct", "1.0", "W-301: Qty x Price vs Current Value tolerance (%)"),
    ("pms_tieout_tolerance_pct", "0.5", "W-302: PMS tie-out tolerance (%)"),
    ("pms_tieout_tolerance_abs_inr", "1000", "W-302: PMS tie-out tolerance (INR)"),
    ("value_move_warning_pct", "20", "W-303: line value move vs previous snapshot (%)"),
    ("account_move_warning_pct", "30", "W-307: account total move (%)"),
    ("fx_deviation_pct", "2.0", "W-313: FX rate deviation from reference (%)"),
    ("fuzzy_auto_threshold", "90", "Instrument match score suggested for one-click confirm"),
    ("fuzzy_candidate_threshold", "75", "Instrument match score for showing top 3 candidates"),
    ("max_snapshot_age_days", "370", "W-211: As-of Date older than this many days"),
    ("stale_account_days", "35", "Firm Home and health dot: account not updated for N days"),
    ("stale_price_days", "5", "Valuation: price older than N trading days is stale"),
    ("boundary_tolerance_days", "7", "Returns: valuation within N days before a period boundary"),
    ("upload_review_expiry_days", "14", "Uploads left in review longer than this are discarded"),
    ("upload_max_mb", "25", "E-002: maximum upload size (MB)"),
    ("upload_max_rows", "20000", "E-002: maximum data rows per upload"),
    ("idle_timeout_minutes", "30", "Session idle timeout (minutes)"),
    ("client_access_restriction_enabled", "false", "Per-client access restriction on/off"),
]


def upgrade() -> None:
    op.create_table(
        "ib_users",
        sa.Column("id", pg.UUID(as_uuid=True), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("email", pg.CITEXT(), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("password_hash", sa.Text()),
        sa.Column("password_changed_at", sa.DateTime(timezone=True)),
        sa.Column("invite_token_hash", sa.Text()),
        sa.Column("invite_expires_at", sa.DateTime(timezone=True)),
        sa.Column("reset_token_hash", sa.Text()),
        sa.Column("reset_expires_at", sa.DateTime(timezone=True)),
        sa.Column("mfa_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("mfa_secret_encrypted", sa.LargeBinary()),
        sa.Column("mfa_recovery_hashes", pg.ARRAY(sa.Text())),
        sa.Column("failed_login_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True)),
        sa.Column("last_login_at", sa.DateTime(timezone=True)),
        sa.Column("invited_by", pg.UUID(as_uuid=True)),
        sa.Column("invited_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("role IN ('admin','analyst','viewer')", name="ck_ib_users_role"),
        sa.ForeignKeyConstraint(
            ["invited_by"], ["ib_users.id"], name="fk_ib_users_invited_by_ib_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ib_users"),
        sa.UniqueConstraint("email", name="uq_ib_users_email"),
    )
    op.create_index(
        "ix_ib_users_invite_token_hash",
        "ib_users",
        ["invite_token_hash"],
        unique=True,
        postgresql_where=sa.text("invite_token_hash IS NOT NULL"),
    )
    op.create_index(
        "ix_ib_users_reset_token_hash",
        "ib_users",
        ["reset_token_hash"],
        unique=True,
        postgresql_where=sa.text("reset_token_hash IS NOT NULL"),
    )

    op.create_table(
        "ib_sessions",
        sa.Column("id", pg.UUID(as_uuid=True), server_default=UUID_DEFAULT, nullable=False),
        sa.Column("user_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("refresh_token_hash", sa.Text(), nullable=False),
        sa.Column("previous_token_hash", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("revoke_reason", sa.Text()),
        sa.Column("ip_address", pg.INET()),
        sa.Column("user_agent", sa.Text()),
        sa.ForeignKeyConstraint(
            ["user_id"], ["ib_users.id"], name="fk_ib_sessions_user_id_ib_users"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_ib_sessions"),
        sa.UniqueConstraint("refresh_token_hash", name="uq_ib_sessions_refresh_token_hash"),
    )
    op.create_index("ix_ib_sessions_user_id", "ib_sessions", ["user_id"])
    op.create_index("ix_ib_sessions_previous_token_hash", "ib_sessions", ["previous_token_hash"])

    op.create_table(
        "ib_audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column(
            "event_time", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("user_id", pg.UUID(as_uuid=True)),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", pg.UUID(as_uuid=True)),
        sa.Column("client_id", pg.UUID(as_uuid=True)),
        sa.Column("batch_id", pg.UUID(as_uuid=True)),
        sa.Column("before_state", pg.JSONB()),
        sa.Column("after_state", pg.JSONB()),
        sa.Column("reason", sa.Text()),
        sa.Column("ip_address", pg.INET()),
        sa.Column("user_agent", sa.Text()),
        sa.Column("request_id", sa.Text()),
        sa.Column("session_id", pg.UUID(as_uuid=True)),
        sa.Column("prev_hash", sa.LargeBinary()),
        sa.Column("row_hash", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_ib_audit_log"),
    )
    op.create_index("ix_ib_audit_log_entity", "ib_audit_log", ["entity_type", "entity_id"])
    op.create_index(
        "ix_ib_audit_log_client_time", "ib_audit_log", ["client_id", sa.text("event_time DESC")]
    )
    op.create_index(
        "ix_ib_audit_log_user_time", "ib_audit_log", ["user_id", sa.text("event_time DESC")]
    )

    op.create_table(
        "ib_settings",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("value", pg.JSONB(), nullable=False),
        sa.Column("description", sa.Text()),
        sa.Column("updated_by", pg.UUID(as_uuid=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["ib_users.id"], name="fk_ib_settings_updated_by_ib_users"
        ),
        sa.PrimaryKeyConstraint("key", name="pk_ib_settings"),
    )

    # Append-only audit log: no UPDATE, DELETE or TRUNCATE for any role (§22.6).
    op.execute(
        """
        CREATE FUNCTION deny_audit_mutation() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'ib_audit_log is append-only (% denied)', TG_OP
                USING ERRCODE = 'insufficient_privilege';
        END;
        $$
        """
    )
    op.execute(
        "CREATE TRIGGER ib_audit_log_deny_mutation BEFORE UPDATE OR DELETE ON ib_audit_log "
        "FOR EACH ROW EXECUTE FUNCTION deny_audit_mutation()"
    )
    op.execute(
        "CREATE TRIGGER ib_audit_log_deny_truncate BEFORE TRUNCATE ON ib_audit_log "
        "FOR EACH STATEMENT EXECUTE FUNCTION deny_audit_mutation()"
    )

    # Privileges: nothing for PUBLIC or platform roles; ib_app without DELETE (§18.1, §22.5).
    for table in (*TABLES, "ib_alembic_version"):
        op.execute(f"REVOKE ALL ON {table} FROM PUBLIC")
    op.execute(
        f"""
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY{list(FOREIGN_ROLES)!r}::text[] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format(
                        'REVOKE ALL ON {", ".join((*TABLES, "ib_alembic_version"))} FROM %I', r
                    );
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute("GRANT SELECT, INSERT, UPDATE ON ib_users, ib_sessions, ib_settings TO ib_app")
    op.execute("GRANT SELECT, INSERT ON ib_audit_log TO ib_app")
    op.execute("REVOKE EXECUTE ON FUNCTION deny_audit_mutation() FROM PUBLIC")

    # Row-level security on every ib_ table; ib_app gets one explicit policy (ADR 0001 item 6).
    for table in ("ib_users", "ib_sessions", "ib_settings"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(
            f"CREATE POLICY ib_app_all ON {table} FOR ALL TO ib_app USING (true) WITH CHECK (true)"
        )
    op.execute("ALTER TABLE ib_audit_log ENABLE ROW LEVEL SECURITY")
    op.execute("CREATE POLICY ib_app_read ON ib_audit_log FOR SELECT TO ib_app USING (true)")
    op.execute("CREATE POLICY ib_app_insert ON ib_audit_log FOR INSERT TO ib_app WITH CHECK (true)")
    op.execute("ALTER TABLE ib_alembic_version ENABLE ROW LEVEL SECURITY")

    # Default settings (§18.10).
    # Fixed constants written as literals, so `alembic upgrade --sql` renders them too.
    def quote(text: str) -> str:
        return "'" + text.replace("'", "''") + "'"

    rows = ",\n        ".join(
        f"({quote(key)}, {quote(json.dumps(json.loads(value)))}::jsonb, {quote(desc)})"
        for key, value, desc in SETTINGS
    )
    op.execute(f"INSERT INTO ib_settings (key, value, description) VALUES\n        {rows}")


def downgrade() -> None:
    op.drop_table("ib_settings")
    op.drop_table("ib_audit_log")
    op.execute("DROP FUNCTION deny_audit_mutation()")
    op.drop_index("ix_ib_sessions_previous_token_hash", table_name="ib_sessions")
    op.drop_index("ix_ib_sessions_user_id", table_name="ib_sessions")
    op.drop_table("ib_sessions")
    op.drop_index("ix_ib_users_reset_token_hash", table_name="ib_users")
    op.drop_index("ix_ib_users_invite_token_hash", table_name="ib_users")
    op.drop_table("ib_users")
