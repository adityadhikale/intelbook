# ADR 0001: Stage 1 platform details and local development without Docker

- Status: Accepted
- Date: 10-Dec-2026
- Author: Crest

## Context

PLAN.md v1.5 §21.0 describes local development with Docker Compose and pins some versions that
were out of date or contradictory when Phase 0 started. The product owner reviewed these points
before any code was written.

## Decisions

1. **Local development uses a Supabase project, not Docker Compose.** A separate Supabase project
   `intelbook-dev` (Free plan, Mumbai `ap-south-1`) is the development database. Email in
   development goes to the terminal (console `EmailSender`); files go to disk (`LocalFileStore`).
   A Dockerfile is still kept for Render and the later Azure move. CI uses a PostgreSQL service
   container.
2. **Integration tests run against a separate `ib_test` database** inside `intelbook-dev` locally,
   and against the CI PostgreSQL container on GitHub Actions. Tests never touch the dev database.
3. **Node.js 26 LTS** replaces Node 20.x (§19.1). Node 20 reached end of life in April 2026 and is
   disabled on Vercel.
4. **Tailwind CSS 4** with current shadcn/ui replaces Tailwind 3.x (§19.1). Next.js stays on 15.x.
5. **PostgreSQL 17** everywhere (Supabase, CI, and Azure in Stage 2) replaces 16 (§18.1, §21.2).
   New Supabase projects run 17.
6. **RLS with an explicit `ib_app` policy.** Every `ib_` table has RLS enabled. With no policies,
   the non-owner role `ib_app` could not read or write, so each table gets one standard policy
   `FOR ALL TO ib_app USING (true) WITH CHECK (true)`. `anon` and `authenticated` (Supabase only)
   have no policy and no grants. This is plain PostgreSQL and works on Azure too.
7. **Role bootstrap.** The baseline Alembic migration runs once as the platform admin role
   (`postgres`) and creates `ib_owner` and `ib_app` without passwords. A one-off command
   `python -m app.cli set-db-passwords` sets the passwords from environment variables, so no
   secret is stored in the repository. Later migrations run as `ib_owner`.
8. **No-AI-attribution scanner allowlist.** The scanner skips only the rule's own wording in
   `docs/PLAN.md` and the scanner's pattern file. Local tool folders stay out of git.
9. **Pull requests are opened by the product owner**, not by tooling.

## Consequences

- PLAN.md §19.1, §18.1, §21.0 and §21.2 should be updated in the next plan revision to match.
- The Free plan project pauses after about 7 days without activity and must be restored from the
  dashboard. Staging and production remain on Pro per §21.0 (separate approval).
