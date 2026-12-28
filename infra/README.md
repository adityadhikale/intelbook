# Infrastructure

Stage 1 (PLAN.md §21.0): Supabase (PostgreSQL + private Storage) in Mumbai, the web app on
Vercel (`bom1`), the API on Render (Singapore). Stage 2 (PLAN.md §21.1–§21.5): Azure, with
Bicep templates added before the move.

Nothing in this repository creates cloud resources by itself. Every account, project and paid
plan below needs approval first (budget: PLAN.md §21.4 and §31 item 7). Before the first real
client's data, compliance must accept that the API processes data in Singapore (§21.0).

| File | Purpose |
|---|---|
| `infra/render.yaml` | Render Blueprint for staging: the API and its worker (two paid Docker services, Starter). The worker also loads the daily prices, once `IB_MARKET_DOWNLOADS` is true. |
| `infra/render-prod.yaml` | The same for prod. |
| `apps/api/Dockerfile` | API image, built from the repository root (it also copies the template spec). |
| `apps/web/vercel.json` | Vercel project settings (function region `bom1`). Vercel reads it from the project root, `apps/web`. |

## How a request flows

Browser → `intelbook.<crest-domain>` (Vercel) → the Next.js middleware forwards `/api/*` to
`IB_API_ORIGIN` (Render) and adds the `X-IB-Proxy-Secret` header on the way.
In staging and prod the API refuses any request without it (403). Only the health checks are
exempt, for Render's probes. So the API cannot be called around the web app, and the client IP
the API sees comes from Vercel. Vercel sets `X-Forwarded-For` to the visitor's IP, and gunicorn
trusts it. Cookies and the CSP stay same-origin.

## Secrets

Generate each one on a trusted machine and paste it straight into the Render or Vercel
dashboard. Never put a secret in chat, a ticket or this repository.

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(48))"
```
Use this for `IB_JWT_SECRET`, `IB_SIGNED_URL_SECRET` and `IB_PROXY_SECRET`.

```powershell
uv run python -c "import base64, os; print(base64.b64encode(os.urandom(32)).decode())"
```
Use this for `IB_FIELD_ENCRYPTION_KEY` and, as a second, different value, `IB_PAN_HASH_KEY`.

- Use different values for staging and prod.
- Keep an offline sealed copy of each environment's `IB_FIELD_ENCRYPTION_KEY` and
  `IB_PAN_HASH_KEY`, held by two Admins. Without the first, MFA secrets and PANs cannot be
  read; without the second, IntelBook can no longer spot the same PAN entered twice.
- The same JWT and field keys must move to Azure in Stage 2 (§21.5).

## Order of first setup (per environment: staging first, then prod)

0. **Names first.** Decide the web address (for example `intelbook-staging.<crest-domain>`).
   Render needs it as `IB_WEB_ORIGIN` before the Vercel project exists.
1. **Supabase**
   - Create a Pro project in Mumbai (`intelbook-staging` / `intelbook-prod`).
   - In project settings, turn the Data API off.
   - Do not create any tables or roles in the dashboard: Alembic owns the schema (§21.0 rules).
   - Create the roles once, from a trusted machine, with the admin URL:
     `uv run python -m app.cli bootstrap-db`. It needs `IB_DATABASE_ADMIN_URL`,
     `IB_OWNER_PASSWORD` and `IB_APP_PASSWORD` in the environment, never in a file you commit.
   - Connection strings use the **session pooler** (port 5432) with `?ssl=require`. The user
     name carries the project ref, for example
     `postgresql+asyncpg://ib_app.<ref>:<password>@<pooler-host>:5432/postgres?ssl=require`.
     Migrations use `ib_owner.<ref>` the same way.
   - In Storage, create two **private** buckets with exactly these names: `ib-uploads` and
     `ib-reports`. Leave "Public bucket" off, set no allowed file types, and add no policies.
   - Under API keys, create a secret key (`sb_secret_...`) for IntelBook. It goes on Render only:
     never on Vercel, and never in a `NEXT_PUBLIC_` variable.
2. **Resend**
   - Add CREST's sender domain and publish its SPF, DKIM and DMARC records (IT).
   - Create one API key per environment, with sending access only.
3. **Render**
   - Create a Blueprint from this repository with the Blueprint path `infra/render.yaml`
     (prod: `infra/render-prod.yaml`, as a second Blueprint, when prod is due).
   - Fill in each `sync: false` value.
   - `IB_WEB_ORIGIN` is the Vercel URL users open, with `https://` and no trailing slash.
   - `IB_SUPABASE_URL` is `https://<ref>.supabase.co`, and `IB_SUPABASE_SECRET_KEY` the secret key.
   - The worker copies its values from the API service. Check in its Environment tab that all of
     them arrived. If one is missing, paste the same value there as on the API.
   - If Render gives a service a different host name, update `IB_ALLOWED_HOSTS`. It must also
     keep `localhost`: Render's health check sends `Host: localhost:<port>`.
   - Each API deploy runs `alembic upgrade head` before starting. Staging deploys from `main` once
     CI passes. Its worker may start a moment before the migration ends: an upload
     read in that moment can show as failed, and is then run again from its page.
   - Prod deploys only when someone starts it: first `ib-api-prod`, and when it is live,
     `ib-worker-prod`. Always deploy both, or the worker keeps running the old version.
   - In the API service's Render shell, run `python -m app.cli check-storage`. It must answer
     "Storage works, and both buckets are private." It leaves one tiny test file in each bucket.
4. **First Admin.** In the Render shell for the service, run
   `python -m app.cli create-admin --email <email> --name "<name>"`. The invite link is printed
   in the shell, not emailed. Open it and set the password and MFA.
5. **Vercel**: one project per environment (`intelbook-staging`, `intelbook-prod`), because a
   project's variables point at one API.
   - Create the project from this repository with Root Directory `apps/web` and framework
     Next.js. `apps/web/vercel.json` sets the region.
   - Set these variables for the **Production** environment only. Preview builds of other
     branches must never reach a real API with the proxy secret.
     - `IB_API_ORIGIN`: the Render URL, e.g. `https://ib-api-staging.onrender.com`.
     - `IB_PROXY_SECRET`: the same value as on Render. It is server-only: never give it a
       `NEXT_PUBLIC_` name.
     - The middleware reads both when it runs; redeploy after changing them.
   - Staging project: Production branch `main`.
   - Prod project:
     - Turn off preview deployments, and turn on Deployment Protection for any that remain.
     - Stop automatic production deploys (Settings → Git → Ignored Build Step: `exit 0`), so
       the web app is released together with the prod API, by hand.
   - Add the custom domain.

## After each deploy

- `https://<render-host>/api/v1/intelbook/health/ready` answers 200.
- A direct call to any other API path on the Render host answers 403.
- Through the Vercel domain, `/api/v1/intelbook/auth/me` answers 401, not 403. A 403 means the
  proxy secret is missing or different on one side.
- Sign-in, MFA and an invite work through the Vercel domain, and the invite email arrives.
- After signing in, the newest sign-in row in `ib_audit_log` (column `ip_address`) shows your
  own public IP, not a Vercel or Render address. If not, the per-IP sign-in limits would treat everyone as
  one visitor: fix this before inviting users.
- The worker's log says "Worker started". A test upload reaches its review page, and a report can
  be made and downloaded.
- The response headers include the CSP, HSTS and `X-Frame-Options: DENY`.

## Before the first real client

Decisions and approvals only CREST can give:

- [ ] Budget for Supabase Pro, Vercel Pro, four Render services (two per environment) and Resend (§21.4).
- [ ] Compliance accepts that the API and worker process data in Singapore (§21.0).
- [ ] The disclaimer wording for reports. Until it is in, every report is marked DRAFT.
- [ ] The sender domain, and the web addresses for staging and prod.
- [ ] NSE, BSE and AMFI allow automatic downloads. Then, on prod: load one real file of each with
      `python -m app.cli load-market-data`, load the year's market holidays (`--source holidays`;
      without them every holiday sends a failure email), set `IB_MARKET_DOWNLOADS` to `"true"` in
      `infra/render-prod.yaml`, sync the Blueprint, deploy both services, and check the value on the
      worker.
- [ ] Retention period and the template sign-off.

Technical, on prod:

- [ ] Point-in-time recovery is on in Supabase, and one restore has been tried on a test project.
- [ ] The nightly second backup runs (see Known limits).
- [ ] An outside uptime check calls `/api/v1/intelbook/health` every 5 minutes.
- [ ] Sentry is connected.
- [ ] A security scan (ZAP) of staging has no open high finding.
- [ ] No two products have names that differ only in capitals or spaces.
- [ ] The figures of a real client agree with the old workbook (`python -m app.cli reconcile`).

## Known limits (Stage 1)

- **Backups of the backup:** the nightly encrypted database copy to `ib-backups` and to a second,
  CREST-controlled place (§21.0) is not built yet. Until then only Supabase's own backups exist.
- **Monitoring:** Sentry is not connected yet. Errors are in the Render logs.
- **Rate limits** (sign-in, links, and requests, uploads and reports per user) are kept in memory per gunicorn worker. With
  `WEB_CONCURRENCY=2` they are effectively twice as loose. Move them to a shared store
  before running more than one instance.
- **Changing any secret on the API service:** the worker keeps its old copy until the Blueprint is
  synced. Check the value on the worker and redeploy it before the old secret is switched off.
- **Changing `IB_PROXY_SECRET`:** set the new value on Render and Vercel together and redeploy
  both. API calls fail in between.
- **Database connections:** each instance opens up to `WEB_CONCURRENCY × (IB_DB_POOL_SIZE +
  IB_DB_MAX_OVERFLOW)` = 10, and the worker up to 4. Keep this within the Supabase pooler's client limit for the
  compute size.
- **Production releases:** the plan's "tag `v*` → production after approval" is a manual
  deploy in the Render and Vercel dashboards for now. A deploy workflow can automate it later.
