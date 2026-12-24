"""ib_purge_sessions(): sign-in sessions are removed 30 days after they expired.

PLAN.md §25.4: sessions are not business records. ib_app has no DELETE on any table (§22.5),
so, as with ib_delete_user() (migration 0004), a SECURITY DEFINER function owned by ib_owner
does this one thing. The 30 days are fixed here and cannot be passed in. Audit rows keep the
session's id.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE FUNCTION public.ib_purge_sessions()
        RETURNS integer
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = ''
        AS $$
        DECLARE
            gone integer;
        BEGIN
            DELETE FROM public.ib_sessions
            WHERE expires_at < pg_catalog.now() - interval '30 days';
            GET DIAGNOSTICS gone = ROW_COUNT;
            RETURN gone;
        END;
        $$
        """
    )
    op.execute("REVOKE EXECUTE ON FUNCTION public.ib_purge_sessions() FROM PUBLIC")
    # Supabase's own roles must never reach it (they exist on Supabase only).
    op.execute(
        """
        DO $$
        DECLARE r text;
        BEGIN
            FOREACH r IN ARRAY ARRAY['anon', 'authenticated', 'service_role'] LOOP
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
                    EXECUTE format(
                        'REVOKE EXECUTE ON FUNCTION public.ib_purge_sessions() FROM %I', r
                    );
                END IF;
            END LOOP;
        END $$
        """
    )
    op.execute("GRANT EXECUTE ON FUNCTION public.ib_purge_sessions() TO ib_app")


def downgrade() -> None:
    op.execute("DROP FUNCTION public.ib_purge_sessions()")
