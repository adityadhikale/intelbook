# IntelBook

Crest's internal portfolio data platform. The plan is in [docs/PLAN.md](docs/PLAN.md); decisions
taken since are in [docs/adr](docs/adr).

## Layout

| Path | What |
|---|---|
| `apps/api` | FastAPI backend (Python 3.12, managed with uv) |
| `apps/web` | Next.js 15 frontend (Node 26, pnpm) |
| `packages/template-spec` | IB-T1.0 Excel template spec (JSON) |
| `infra` | Stage 1 platform config and setup notes |
| `docs` | Plan, ADRs, data dictionary |

## Local development

Prerequisites: Node 26, pnpm, uv (which installs Python 3.12). No Docker is needed locally.

```powershell
pnpm install
cd apps/api; uv sync
```

API: `uv run uvicorn main:app --reload` (from `apps/api`).
Web: `pnpm web dev` (from the repo root). The web app forwards `/api/*` to the API.

Excel template (from `apps/api`): `uv run python -m app.cli template-blank --out var/templates`
writes a blank IB-T1.0 workbook; the spec is in `packages/template-spec`.

Once per clone, enable the commit-message check:

```powershell
git config core.hooksPath .githooks
```

## Checks

No AI attribution (PLAN.md §22.9), from the repo root:
`python tools/no_ai_check/check.py files`. CI also checks commit messages and pull-request text.
Scanner tests (from `tools`): `uv run --project ../apps/api pytest`.


API (from `apps/api`): `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy`,
`uv run pytest`.
Web (from `apps/web`): `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm e2e`.

`pnpm e2e` (Playwright) starts its own API on port 8100 and web server on port 3100, so it can
run beside your dev servers. The API rebuilds the test database named by
`IB_TEST_DATABASE_URL` / `IB_TEST_DATABASE_MIGRATION_URL` in `apps/api/.env` (it refuses any
database whose name does not end in `_test`) and seeds synthetic users. Emails go to
`apps/web/e2e/.state/outbox/`, where the tests pick up invite links. A full run takes about
five minutes, mostly waiting for fresh MFA codes. It tests a production build in `.next-e2e`
(never your `.next`) and points the ignored `next-env.d.ts` there; your next `pnpm web dev`
points it back.

Client data never goes in this repository. Use synthetic or anonymised data only.
