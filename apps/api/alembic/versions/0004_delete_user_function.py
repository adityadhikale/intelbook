"""ib_delete_user(): the one way the app can permanently delete a user.

PLAN.md §22.5 keeps ib_app without DELETE on every table. Agreed with the product owner as the
single exception (§5.1): an Admin may permanently delete a user who never accepted the
invitation, and, outside production (dummy data only), any user. The rules live in this
SECURITY DEFINER function, owned by ib_owner; ib_app may only EXECUTE it:

- never the acting user, never the last usable Admin (active, password set, MFA on);
- the acting user must be an active Admin;
- a user who accepted the invitation only when the database is not production. Acceptance is
  read from the password hash and from the append-only audit log (PASSWORD_SET), which ib_app
  cannot change. Whether the database is production is fixed in the function when the
  migration runs: it is non-production only when IB_ENVIRONMENT is set explicitly to dev,
  test or staging, so a migration run without it fails safe;
- a user other records still point at (created_by and the like, from Phase 1) is refused as
  "in_use": deactivate them instead.

The function clears invited_by and ib_settings.updated_by, deletes the user's sessions and
then the user. Audit rows keep the user's id; the audit log is never changed.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-16
"""

from collections.abc import Sequence

from alembic import op

from app.core.config import get_settings

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The same advisory lock as app.services.auth.ADMIN_CHANGE_LOCK ("ibadmin").
ADMIN_CHANGE_LOCK = 0x696261646D696E


def upgrade() -> None:
    settings = get_settings()
    # Fail safe: only an explicit non-production IB_ENVIRONMENT bakes "false".
    production = not (
        "environment" in settings.model_fields_set
        and settings.environment in ("dev", "test", "staging")
    )
    op.execute(
        f"""
        CREATE FUNCTION public.ib_delete_user(p_user_id uuid, p_actor_id uuid)
        RETURNS text
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = ''
        AS $$
        DECLARE
            target public.ib_users%ROWTYPE;
            usable_admins integer;
            production constant boolean := {"true" if production else "false"};
        BEGIN
            PERFORM pg_catalog.pg_advisory_xact_lock({ADMIN_CHANGE_LOCK});
            SELECT * INTO target FROM public.ib_users WHERE id = p_user_id FOR UPDATE;
            IF NOT FOUND THEN
                RETURN 'not_found';
            END IF;
            IF p_actor_id IS NULL OR p_user_id = p_actor_id THEN
                RETURN 'self';
            END IF;
            IF NOT EXISTS (
                SELECT 1 FROM public.ib_users
                WHERE id = p_actor_id AND role = 'admin' AND is_active
            ) THEN
                RETURN 'not_admin';
            END IF;
            IF production AND (
                target.password_hash IS NOT NULL
                OR EXISTS (
                    SELECT 1 FROM public.ib_audit_log
                    WHERE entity_type = 'user' AND entity_id = p_user_id
                        AND event_type = 'PASSWORD_SET'
                )
            ) THEN
                RETURN 'accepted';
            END IF;
            IF target.role = 'admin' AND target.is_active
                    AND target.password_hash IS NOT NULL AND target.mfa_enabled THEN
                SELECT count(*) INTO usable_admins FROM public.ib_users
                WHERE role = 'admin' AND is_active
                    AND password_hash IS NOT NULL AND mfa_enabled;
                IF usable_admins <= 1 THEN
                    RETURN 'last_admin';
                END IF;
            END IF;
            -- One sub-block, so "in_use" leaves nothing changed behind.
            BEGIN
                UPDATE public.ib_users SET invited_by = NULL WHERE invited_by = p_user_id;
                UPDATE public.ib_settings SET updated_by = NULL WHERE updated_by = p_user_id;
                DELETE FROM public.ib_sessions WHERE user_id = p_user_id;
                DELETE FROM public.ib_users WHERE id = p_user_id;
            EXCEPTION WHEN foreign_key_violation THEN
                RETURN 'in_use';
            END;
            RETURN 'deleted';
        END;
        $$
        """
    )
    op.execute("REVOKE EXECUTE ON FUNCTION public.ib_delete_user(uuid, uuid) FROM PUBLIC")
    # Supabase's own roles must never reach it (they exist on Supabase only).
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format(
                        'REVOKE EXECUTE ON FUNCTION public.ib_delete_user(uuid, uuid) FROM %I', r
                    );
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute("GRANT EXECUTE ON FUNCTION public.ib_delete_user(uuid, uuid) TO ib_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.ib_delete_user(uuid, uuid)")
