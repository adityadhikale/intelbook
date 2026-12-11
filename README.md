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

Client data never goes in this repository. Use synthetic or anonymised data only.
