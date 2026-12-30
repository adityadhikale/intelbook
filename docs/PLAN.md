# IntelBook — Product Requirements & Technical Plan (v1.18)

Internal portfolio data platform for CREST. Single source of truth for the development team: product scope, data model, template, flows, architecture, security, testing and delivery plan.

---

## 0. Document Control

### 0.1 Version history

| Version | Date | Author | Summary |
|---|---|---|---|
| 1.0 | 08-Dec-2026 | CREST | First draft (not approved) |
| 1.1 | 08-Dec-2026 | CREST | Next.js + FastAPI, Supabase early phase, one standard Excel template |
| 1.2 | 08-Dec-2026 | CREST | Added the strict no-AI-attribution rule |
| 1.3 | 09-Dec-2026 | CREST tech lead | Rewritten as a PRD: Azure from Phase 1, in-house login, `ib_` schema, API and folder layout, NFRs, rollout |
| **1.4** | **10-Dec-2026** | **CREST** | **v1.3 made precise: every contradiction resolved to one rule, full template column spec, complete data model and API, returns formulas, market data, edge cases, open items and budget restored from v1.2. Appendix A lists every place v1.4 differs from v1.3.** |
| **1.5** | **10-Dec-2026** | **CREST** | **Two-stage hosting: Stage 1 (development and early clients) on Supabase (Postgres + Storage) with the web app on Vercel and the API on Render; Stage 2 on Azure after 2–3 clients. In-house login unchanged. New §21.0 (Stage 1 platform) and §21.5 (migration to Azure). Appendix A2 lists the v1.5 changes.** |
| **1.6** | **16-Dec-2026** | **CREST** | **Client ID format `CCL-000001`. Client classification by business line (RIA, PMS, Outer PMS) with a category per line. Product list replaced by the CREST fund list grouped by business line. Storage is Supabase only until the Azure move. Appendix A3 lists the v1.6 changes.** |
| **1.7** | **23-Dec-2026** | **CREST** | **Report PDFs are drawn with ReportLab instead of WeasyPrint, which needs system libraries on Windows and on the host (M10, §20.1, §20.2, §20.7, §26.1). What each report section shows and leaves out is written down in M10; `ib_reports` gains `is_draft`, `file_size` and `failure_detail` (§18.9).** |
| **1.8** | **24-Dec-2026** | **CREST** | **Until Stage 2 the nightly audit check, session clean-up and upload expiry run in `ib-worker` after 01:00 IST, not in a separate `ib-nightly` cron job (§21.0). Every active Admin is emailed when a full PAN is shown or the audit chain breaks (§23.3).** |
| **1.9** | **25-Dec-2026** | **CREST** | **The upload review reports what the commit would refuse: E-216 to E-219 and E-241. The codes D-105, E-299, W-299 and I-299 are written down (§11).** |
| **1.10** | **26-Dec-2026** | **CREST** | **More of what the commit would refuse is reported by the upload review: E-221 to E-224 and E-242, for Products & Fees. Two products whose names differ only in capitals or spacing are no longer allowed (M8).** |
| **1.11** | **26-Dec-2026** | **CREST** | **Returns rules made precise: "partial" is for FYTD only, a period with a missing part has no result, no net return with catch-up until its formula is agreed, and where the high-water mark starts. Also: estimated withdrawals at market value, flows recorded before their holdings, fee days without a valuation, fee changes during a year, old exchange rates (§12.1, §12.3, §12.4).** |
| **1.12** | **28-Dec-2026** | **CREST** | **Until Stage 2 the daily price loads run in `ib-worker`, not in a separate `ib-marketdata` cron job (§21.0). Their times and retries, the catch-up after an outage and when Admins are emailed are written down; automatic downloads stay off until the publishers' terms are confirmed, and rates, benchmark values and holidays are loaded from files (M12, §13).** |
| **1.13** | **28-Dec-2026** | **CREST** | **Holdings are shown at market prices where there are any. A price fall of more than 20% keeps the entered value and asks to check for a split or a bonus issue (§12.1). `ib_app` may delete rows in the two calculated tables only (§8).** |
| **1.14** | **28-Dec-2026** | **CREST** | **`ib_valuation_daily` also holds the advised value and the advised invested amount, so that returns leave out holdings outside CREST advice inside an advised account. `ib_prices` marks sharp falls when prices are loaded, so that pages open fast (§18.6, §18.9). The worker keeps the daily values current. The application may delete rows in the two calculated tables only (§22.5).** |
| **1.15** | **29-Dec-2026** | **CREST** | **Returns of clients, products and the firm: the manager's fees are already in PMS and fund values and the return after fees takes off CREST's fee; a new account is new money at its first value; how returns add up over accounts, holdings and asset classes; which account belongs to which product; `ib_performance_cache` also holds the dates covered and the cautions (§12.6, §18.9).** |
| **1.16** | **30-Dec-2026** | **CREST** | **Where returns add up several accounts, holdings older than a recorded flow are used, with the flow added, on the day another account starts or closes, and the return is labelled estimated (§12.3).** |
| **1.17** | **30-Dec-2026** | **CREST** | **How XIRR is shown; a change of exchange rate is not money put in or taken out; foreign holdings also show their return in their own currency; product NAVs are entered in the portal and do not yet value holdings (§12.6). Migration 0026.** |
| **1.18** | **30-Dec-2026** | **CREST** | **Advisory portal: Analysts and Admins write firm views; how a plan is compared with the holdings; one active plan per name, the one with the newest date; status history; fund house of an instrument, concentration across clients and limits with warnings; the report sections "Returns against the benchmark" and "Allocation plan against actual" (M6, M7, M10, §15, §16, §17.2, §18.6, §18.8, §18.10). Migration 0027.** |

### 0.2 How to read this document

- **Sections 1–7**: what we are building and why (product, users, scope).
- **Sections 8–16**: how it must behave (modules, template, upload pipeline, rules, returns, screens, permissions).
- **Sections 17–25**: how it is built (API, database, frontend, backend, Azure, security, logging, errors, NFRs).
- **Sections 26–30**: how it is tested, shipped and planned.
- **Appendix A**: decisions that changed or were clarified relative to v1.3. **Appendix B**: design for direct statement import (later phase).
- Words **must / must not** are requirements. **Should** is a strong recommendation. **May** is optional.
- When two parts of this document seem to disagree, the more specific section wins (e.g. §11 validation codes win over a summary sentence in §8).

### 0.3 Decisions in force

| Topic | Decision |
|---|---|
| Frontend | Next.js 15 (App Router, React, TypeScript) in `intelbook/apps/web` |
| Backend | Python 3.12 + FastAPI in `intelbook/apps/api` |
| Database | **Stage 1 (now): Supabase PostgreSQL**, Mumbai region (ap-south-1), for development and the early phase. **Stage 2: Azure Database for PostgreSQL — Flexible Server**, India region. All tables prefixed `ib_`. Alembic owns the schema; only standard PostgreSQL is used so the move is a dump and restore. |
| Hosting | **Stage 1**: Supabase (database + Storage), Next.js on **Vercel**, FastAPI (Docker) on **Render**, email via a transactional provider. **Stage 2**: Azure (Container Apps, Blob Storage, Key Vault, Communication Services). The move happens after **2–3 clients are onboarded** (§21.5). |
| Supabase usage limits | Supabase is used **only** as managed PostgreSQL and private file storage. **Not used**: Supabase Auth, the Data API (PostgREST), Realtime, Edge Functions, the `supabase-js` client in the browser. This keeps the Azure move simple. |
| Login | Internal tool: **login only, no sign-up page**. Admins invite users from IntelBook; the invitee sets a password from a one-time link. Roles **Admin / Analyst / Viewer**. MFA (TOTP) mandatory for Admins. |
| Data input (early phase) | **One standard IntelBook Excel template (IB-T1.0)**, round-tripped: download (blank / pre-filled current / pre-filled next update) → edit in Excel → upload → auto-routing → review → commit. CSV, broker/PMS/AA statements, PDF and screenshots come after deployment (Appendix B). |
| Manual edits | Allowed by template re-upload or in-portal edit; every edit needs a reason and is audited; no hard deletes |
| Return history | Dated holding **snapshots** first (plus an optional Cash Flows sheet); **transactions** in Phase 4 for exact TWR/XIRR and tax |
| Prices | Automatic daily prices, MF NAVs, USD/INR and benchmark values from Phase 2 |
| Client access | Clients never log in. They receive read-only PDF/Excel reports generated by IntelBook. |
| Advisory | Views, review notes, action plans and allocation plans are written by CREST |
| Business lines | A client is in one or more of **RIA**, **PMS** and **Outer PMS** at the same time. RIA category: Individual or Non-Individual. PMS category: Individual, Non-Individual or NRI. One category per client per line; Outer PMS has none (M2) |
| Products | Grouped by business line, shared across clients; each product sends its own statement per client. **RIA**: RIA Only. **PMS** (CREST's own): CREST Value Fund, Alpha Yield Fund (a client may be in both). **Outer PMS**: Pinetree, Countercyclical, ARGA, Maximal, Alt, Others (M8) |
| Fees | Different per client, set by CREST. Products carry default terms; client terms override them; all fee terms are effective-dated |
| AI attribution | **Strictly none** (see the rule below and §22.9) |

> **STRICT RULE: no AI watermark or attribution.** Nothing in or about IntelBook may carry any watermark, signature, credit, "generated by" note or co-author line naming AI, Claude or any AI tool. This covers the application UI, client reports (PDF/Excel), exported and downloaded files (including the Excel template), file and document metadata (author, creator, producer), source code and code comments, commit messages (no `Co-Authored-By` AI trailers), pull requests, release notes, and all project documents including this plan. Reviewers must reject any change that adds one. A mandatory CI check fails the build if such text is found. All work is attributed only to CREST and its team.

---

## 1. Product Overview

IntelBook is CREST's internal portfolio data platform: a login-only web application that centralises every client's holdings, advisory content and performance data. It has no public sign-up and no client-facing login.

**Core premise.** The research and ops team downloads a standard Excel workbook per client, fills or edits it, and uploads it back. IntelBook works out where each row belongs (client, holder, account, instrument), validates it, shows exactly what will change, and on approval stores it with a full audit trail. It then computes valuations and returns and produces read-only client reports.

**What IntelBook replaces.** Today each client has a hand-built Excel workbook that doubles as the client deliverable. It has no version control, no audit trail, a different layout per client, and the same manual reconciliation work every month.

| Attribute | Value |
|---|---|
| Classification | Internal — CREST only |
| Access | Login only, invite-based, no self-registration |
| Primary input | IntelBook Excel template (IB-T1.0) + in-portal edits |
| Primary output | Valuations, returns, advisory views, PDF/Excel client reports |
| Unit of organisation | Client (Client ID) → Holder → Account → Snapshot → Holding line |
| Hosting | Stage 1: Supabase (Mumbai) + Vercel + Render. Stage 2: Azure, India region |
| AI attribution | None — strictly prohibited in all UI, code, reports, commits, metadata and documents |

**What IntelBook delivers:**

1. A client directory keyed by **Client ID** → holders → accounts → holdings.
2. The template round-trip as the way data gets in during the early phase.
3. Small in-portal edits for quick fixes, every change audited, nothing hard-deleted.
4. Shared **products** that many clients invest in, with per-client fee terms set by CREST.
5. **Returns**: absolute, MTD/QTD/FYTD/YTD, Indian FY quarters, yearly, 1Y/3Y/5Y/since inception, vs benchmarks, at every level (holding → account → holder → sleeve → client → product → firm).
6. The **advisory layer** (views, review notes, action plans, allocation plans, data requests), authored by CREST.
7. **Read-only client reports** (PDF/Excel) instead of sharing a working file.
8. A **global internal database** across all clients: who holds what, product AUM, overlaps, firm-level totals.

---

## 2. Background and Problem Statement

CREST manages each client's portfolio in a hand-built Excel workbook that is also the client deliverable. This has six compounding problems:

1. **No audit trail.** Anyone (including the client) can edit or delete a cell; there is no record of who changed what or when.
2. **Inconsistent formats.** Every workbook is laid out differently, so the same reconciliation work is repeated for each client every month and nothing can be aggregated across clients.
3. **Data-quality errors.** `#REF!` formula errors, the same stock spelled differently in two accounts, the same ETF in two accounts at different costs, an unconfirmed ticker (RIIT), non-advised holdings mixed into advised accounts, PMS stocks at risk of being counted twice.
4. **Fragmentation.** Values come from seven sources (demat, PMS statement, MF platform, broker, IndMoney, CREST AA report, manual entry) with different as-of dates and units (some in ₹ Lakh with rounding, some in ₹). "Invested" is derived three different ways.
5. **No advisory structure.** Buy/Hold/Sell views, review notes, action plans and allocation plans live in ad-hoc columns with no versioning, status tracking or history.
6. **Client-access risk.** Sharing the working file exposes internal notes, reconciliation notes and memo positions.

### 2.1 The reference client (acceptance benchmark)

The family-office workbook in `A:\CREST\IntelBook\Documents\` (Dec-26) is the worst case and the **Phase 1 acceptance test**:

| Dimension | Reference client |
|---|---|
| Structure | One family; **5 legal holders** (individuals + 2 HUFs) |
| Accounts | **13 accounts**: 10 advised, 3 non-advised (memo) |
| Asset types | **9**: listed stocks, unlisted stock (valued ₹0), PMS (stocks + bank balance + charges payable), mutual funds, equity/gold/silver ETFs, REITs/InvITs, US stocks (USD), offshore fund (shares × NAV in USD), cash lines |
| Sources | 7, with different as-of dates |
| Known problems | `#REF!` errors; duplicate spellings; same ETF in two accounts at different costs; unconfirmed ticker RIIT; non-advised holdings (Info Edge, 23 MFs, Nifty BeES) inside advised accounts; PMS stocks at risk of double counting |
| Advisory content | Buy/Hold/Sell views, review notes, action plan with statuses, allocation plan with fees/hurdles/expected returns, reconciliation notes, data still needed from the client |

IntelBook must load this client cleanly and reproduce the workbook's Dashboard totals per account and sleeve within tolerance (§26.6).

---

## 3. Objectives and Expected Outcomes

| # | Objective | Measurable outcome |
|---|---|---|
| O1 | Single source of truth for all client portfolio data | Reference client managed only in IntelBook by end of Phase 1; no parallel Excel |
| O2 | Eliminate manual reconciliation | Monthly update for one client < 15 min; onboarding with a filled template < 30 min |
| O3 | Full audit trail | Every create/update/delete/restore/commit/export/login/role change logged; every uploaded file retained ≥ 5 years |
| O4 | Automated return calculation | MTD/QTD/FYTD/YTD/FY quarters/1Y/3Y/5Y/since inception, vs benchmark, at holding, account, holder, sleeve, client, product and firm level (Phase 2) |
| O5 | Advisory content in one place | Views, review notes, action plans, allocation plans and data requests authored, versioned and tracked in IntelBook |
| O6 | Client reports from clean data | PDF/Excel reports generated only from IntelBook data; internal content never exposed |
| O7 | Instrument master quality | ISIN-first matching, alias learning, unverified-instrument queue owned by the data steward; ≥ 95% of rows auto-matched after the first two months |
| O8 | Scalable | 500 clients, 5,000 accounts, 100,000 holding lines per month without redesign |

---

## 4. Scope and Out-of-Scope Items

### 4.1 Scope by phase

This table is the single authority for phasing. The roadmap in §30 schedules exactly this scope.

| Phase | Name | In scope |
|---|---|---|
| 0 | Foundations (2 weeks) | Supabase projects (staging, prod) in Mumbai, Vercel and Render setup, repo + CI/CD, in-house login with MFA, roles, audit middleware, **template IB-T1.0 spec frozen** with the research team, Client ID / code conventions agreed |
| 1 | MVP: template round-trip (8 weeks) | Client directory; template download (blank / current / next update) and upload with routing, validation, review screen, commit; snapshots with versions, restore and soft delete; in-portal quick edits; instrument master (seeded, alias learning, unverified queue, merge); **products, client investments and fee terms stored** (from the template and portal); **advisory content stored and listed** (from the template and portal); client overview with entered values, P&L and return on cost; consolidated holdings; basic client report (PDF + values-only Excel) with archive; Admin (users, settings, template versions, audit viewer, restore); reference client loaded |
| 2 | Prices and returns (5 weeks) | Daily NSE/BSE prices, AMFI NAVs, USD/INR, benchmark values; marked valuations; returns engine (Modified Dietz chain-linked, estimated XIRR, Indian FY periods, gross/net of fees, vs benchmark); historical back-fill; firm home dashboard; product pages with AUM, NAV and returns; value-over-time charts |
| 3 | Advisory portal (4 weeks) | Firm views board; action-plan board with history; allocation plans with versions and **plan vs actual**; overlap and concentration analytics; advisory sections in client reports; full report section picker |
| 4 | Transactions and tax (6 weeks) | Transactions sheet + portal entry (BUY/SELL/SIP/SWITCH/SUBSCRIPTION/REDEMPTION/DIVIDEND/DISTRIBUTION/FEE/TAX/DEPOSIT/WITHDRAWAL/CORPORATE_ACTION); exact TWR and XIRR; realised P&L; FIFO tax lots; STCG/LTCG; tax-loss harvesting shortlist; corporate actions; actual fee transactions; CREST fee calculation per client |
| 5 | More inputs and client access (later) | Direct statement readers (CREST AA report, brokers, MF platforms, IndMoney, each product's statement), CSV import, PDF/screenshot extraction with human review, client read-only logins, Account Aggregator integration |

### 4.2 Out of scope for all phases of this document

- Mobile app (IntelBook is desktop-first).
- Client self-service portal before Phase 5 (clients receive exports only).
- Any automated import that writes to the database without a human review and commit.
- Order placement, trading or any money movement.
- Any AI/Claude watermark, credit or attribution anywhere in the application, its code, commits, reports, metadata or documents.

---

## 5. Users, Roles and Personas

There are three roles. All users are created by an Admin inside IntelBook. **Default deny**: every API endpoint declares the roles it allows; anything not declared is refused.

| Role | Who | Permissions (summary; full matrix in §16) |
|---|---|---|
| **Admin** | Head of research / ops lead | Everything: users and roles, products and default fees, instrument master verify/merge, template versions, settings, full audit log, restore soft-deleted items and old snapshot versions, override the stale-file check with a reason, reveal full PAN |
| **Analyst** | Research and ops team | Download and upload templates, commit or discard uploads; create clients/holders/accounts; in-portal edits with reason; create/edit advisory content; set client fee terms; generate and download reports; resolve instrument matches during review |
| **Viewer** | Advisors, management | Read all client data, advisory content (except reconciliation notes) and reports; generate and download reports; cannot change any data |

### 5.1 Account and session rules

- **Invite only.** Admin enters name, email and role; IntelBook emails a one-time link (valid 72 hours). The invitee sets a password and, if Admin, enrols MFA before first use. There is no sign-up page and no public "create account" route.
- **Role is chosen at invitation**, so a user is never without a role. Deactivated users (`is_active = false`) cannot log in and all their sessions are revoked immediately.
- **Permanent delete** (agreed with the product owner, 16-Dec-2026): an Admin may permanently delete a user who never accepted the invitation, and, outside production (dummy data only), any user; never themself, the last usable Admin, or a user other records still point at (`created_by` and the like; deactivate them instead, and never clear those columns to make a delete pass). A warning dialog requires typing the user's email; the API checks it again; `USER_DELETE` is audited with the user's summary. In production, people who accepted their invitation are deactivated, not deleted. The database function re-checks every rule, reads acceptance from the password hash and from the audit log (`PASSWORD_SET`), and counts as non-production only when `IB_ENVIRONMENT` was explicitly dev, test or staging when its migration ran.
- **MFA**: TOTP (authenticator app) **mandatory for Admins**, available to everyone (recommended). Ten single-use recovery codes are issued at enrolment. Admins can reset another user's MFA (audited).
- **Password reset**: there is no self-service "Forgot password" link. A user who forgets the password asks an Admin, who clicks **Send reset link** in Admin → Users; the emailed link expires in **1 hour**.
- **Password policy**: minimum 12 characters, checked against a common-password list; stored as bcrypt (cost 12). Five failed logins lock the account for 15 minutes (audited `LOGIN_LOCKED`).
- **Sessions**: access token 15 minutes; refresh token 7 days with rotation; **idle timeout 2 hours** (no API activity → refresh refused); absolute session limit 12 hours.
- **Per-client restriction** (`ib_user_client_access`) exists in the schema and is switched off at launch (setting `client_access_restriction_enabled = false`).

### 5.2 Personas

**Admin — Head of Research / Ops Lead.** Creates and manages users; sets up products and default fees; reviews the unverified-instrument queue and merges duplicates; manages template versions when the spec changes; edits tolerances; monitors the audit log; restores soft-deleted data. Requires MFA.

**Analyst — Research / Ops team.** The primary daily user. Downloads a client's template, edits it in Excel, uploads it, reviews the change set, resolves instrument matches and warnings, and commits. Writes advisory content and generates client reports. Needs fast access to upload history and the review screen.

**Viewer — Advisor / Management.** Reads portfolio data and advisory content; generates and downloads PDF/Excel reports for client meetings. Cannot make changes.

**Data steward** (an Analyst or Admin named by CREST). Owns the template spec, the instrument master and sample data; clears the unverified queue weekly.

---

## 6. Glossary

| Term | Meaning |
|---|---|
| **Client** | The relationship CREST manages, identified by **Client ID** (`client_code`, format `CCL-000001`). A client can be a family. A client is in one or more business lines (RIA, PMS, Outer PMS). |
| **Business line** | RIA, PMS or Outer PMS. A client may be in several at once, with one category in each: RIA Individual / Non-Individual; PMS Individual / Non-Individual / NRI; Outer PMS no category. |
| **Holder** | A legal owner inside the client: individual, HUF, company, trust, LLP, partnership. Has a **Holder Code**, PAN and tax status. |
| **Account** | Where assets sit: demat, PMS, MF platform or folio, ETF demat, offshore fund, US broker, AIF, bank, etc. Has an **Account Code**, provider, external reference (DP ID / client ID / folio / OFIN), currency, **Advised Y/N**, optional Product link and Sleeve. |
| **Sleeve** | CREST's grouping of accounts for reporting (e.g. "Core Equity", "PMS", "Global", "Debt & Cash"). Free text from a managed list. |
| **Instrument** | A security in the master list, keyed by ISIN where one exists (stock, MF scheme, ETF, REIT/InvIT, offshore fund class, unlisted share, bond, FD, cash line, payable). |
| **Product** | A fund or strategy in one business line: RIA Only (RIA); CREST Value Fund, Alpha Yield Fund (PMS); Pinetree, Countercyclical, ARGA, Maximal, Alt, Others (Outer PMS). Has default fee terms, mandate, benchmark, NAV history. |
| **Client investment** | One account's investment in one product (dates, committed and subscribed amounts, fee terms). |
| **Snapshot** | All positions of **one account as of one date**. History = sequence of snapshots. A snapshot can have several **versions**; only one is current. |
| **Holding line** | One position inside a snapshot. |
| **Template** | The standard IntelBook Excel workbook, versioned (`IB-T1.0`). |
| **Upload** | One uploaded template file and its processing result (change set, errors, warnings). |
| **Change set** | The list of Added / Updated / Unchanged / Removed / Missing rows an upload would cause. Nothing is written until commit. |
| **Data version** | A counter per client, increased by 1 on every commit or in-portal edit; written into downloaded templates to detect stale uploads. |
| **Advised / non-advised** | Non-advised accounts or holdings are stored and shown as **memo** and excluded from advised totals and returns. |
| **Entered value** | The value typed in the template. **Marked value** = quantity × daily price/NAV × FX (Phase 2). |
| **Reported** | A figure taken from a source statement (platform XIRR, PMS reported return), stored and shown separately, never mixed with computed figures. |
| **Indian FY** | 1 April – 31 March. Q1 Apr–Jun, Q2 Jul–Sep, Q3 Oct–Dec, Q4 Jan–Mar. FY label "FY27" = 1-Apr-2026 to 31-Mar-2027. |

---

## 7. Functional Requirements Overview

| # | Module | Phase | Key capability |
|---|---|---|---|
| M1 | Authentication and session | 0 | Invite-only login, JWT, MFA, roles, idle timeout, lockout, audit |
| M2 | Client directory | 1 | Clients, holders, accounts; natural keys; soft delete; PAN encryption |
| M3 | Excel template | 0–1 | IB-T1.0 spec, download (blank / current / next update), openpyxl writer, versioned spec |
| M4 | Upload and import | 1 | File store, structure check, routing, matching, validation, change set, review, commit/discard |
| M5 | Holdings and snapshots | 1 | Snapshot per account + date, versions, restore, source badge, in-portal edit |
| M6 | Instrument master | 1 | ISIN-first matching, aliases, fuzzy matching, unverified queue, merge tool |
| M7 | Advisory content | 1 (store/list) → 3 (boards, plan vs actual) | Firm/client views, review notes, action items, allocation plans, data requests, reconciliation notes |
| M8 | Products and fees | 1 (store) → 2 (product pages, NAV, net returns) | Products, client investments, effective-dated fee schedules |
| M9 | Analytics and returns | 1 (entered values, P&L) → 2 (marked values, returns engine) → 4 (exact) | Valuation, returns, consolidated holdings, benchmarks |
| M10 | Reports and exports | 1 (basic) → 3 (full sections) | PDF (ReportLab), values-only Excel, archive, CREST watermark |
| M11 | Admin | 0–1 | Users/roles, products, instrument master, template versions, settings, audit viewer, restore, market-data status |
| M12 | Market data | 2 | NSE/BSE prices, AMFI NAVs, USD/INR, benchmarks; scheduled daily job |

### 7.1 High-level flow (monthly update)

```
Analyst opens client ─► Download template (Pre-filled: next update)
   ─► edits in Excel ─► Upload
   ─► IntelBook: store file → structure check → identify client → stale-file check
                 → read & normalise → match instruments → validate → change set
   ─► Review screen (Added / Updated / Removed / Missing, totals before → after,
                     errors, warnings to acknowledge, instrument matches to confirm)
   ─► Commit (one DB transaction, data_version + 1, audit rows)
       or Discard (kept as Discarded for audit)
   ─► background: recompute valuations and returns for affected accounts
```

### 7.2 Data integrity guarantees

1. Every commit is **one database transaction**; partial commits are impossible.
2. Rows missing from an upload are **never auto-deleted**. Master and advisory rows missing from the file appear as "Missing — mark inactive / archive?" (unchecked by default).
3. Holdings: same account + same as-of date = **new version** of that snapshot (old version kept and restorable). New date = new snapshot. Accounts with no rows in the file are untouched.
4. Advisory rows with an ID update that row; without an ID they create a row.
5. Fee changes create a **new effective-dated row**; the old row is kept.
6. No hard deletes anywhere in the application; every removal is a soft delete with who/when/why. One agreed exception: an Admin may permanently delete a user (§5.1, §22.5).
7. Every number shown can be traced to its source: an upload file (and row), a portal edit (who, when, reason) or the migration.

---

## 8. Detailed Module Requirements

Each module states what it does, why, who uses it, its requirements, and success/failure behaviour. Table and column names refer to §18.

### M1 — Authentication and Session

**What.** User identity, invitation, login, MFA, session lifecycle and role enforcement. **Why.** IntelBook holds PAN, portfolio values and advisory content; unauthorised access or privilege escalation is the top risk. **Who.** All users log in; Admins manage users.

**Invitation workflow.**
1. Admin → Admin → Users → **Invite user**: full name, email, role.
2. Backend creates `ib_users` row (`password_hash = null`, `invite_token_hash`, `invite_expires_at = now + 72 h`), writes `USER_INVITE` audit row and sends the invite email via Azure Communication Services.
3. Invitee opens `/invite/<token>` → sets password (policy §5.1) → if role is Admin, must enrol TOTP (QR code + 10 recovery codes) before continuing.
4. Token is single-use; hash cleared on use. Expired token → "This invitation has expired. Ask an Admin to resend it." Admin can **Resend invite** (new token, old one invalid).

**Login workflow.**
1. `/login`: email + password. No sign-up link, no forgot-password link (§5.1).
2. `POST /auth/token` checks `is_active`, lockout and password. If MFA is enabled, returns `mfa_required` with a 5-minute MFA ticket; the user enters the 6-digit code (or a recovery code) → `POST /auth/mfa/verify`.
3. On success: access token (JWT, 15 min) in the response body (held in memory by the frontend) and refresh token in an HTTP-only, Secure, SameSite=Strict cookie scoped to `/api/v1/intelbook/auth`. A row is written to `ib_sessions`.
4. Redirect to Firm Home (`/dashboard`).

**Requirements.**
- JWT signed HS256 with `IB_JWT_SECRET` from the secret store (Stage 1: Render environment variables; Stage 2: Azure Key Vault); header carries `kid` so the secret can be rotated. Claims: `sub` (user id), `sid` (session id), `role` (**UI hint only**), `iat`, `exp`.
- **The backend never trusts the role claim.** On every request `get_current_user()` loads the user and session from the database (cached ≤ 30 s per process) and checks `is_active`, session not revoked and role. Role changes and deactivation therefore take effect within 30 seconds.
- Refresh: `POST /auth/refresh` rotates the refresh token (old one invalidated; reuse of an old token revokes the whole session as a theft signal). Refused if `now − last_seen_at > 2 h` (idle) or `now − created_at > 12 h` (absolute).
- Frontend refreshes proactively 30 s before access-token expiry using one shared refresh promise (no parallel refresh race).
- Logout: `POST /auth/logout` sets `ib_sessions.revoked_at`, clears the cookie.
- Audit events: `LOGIN`, `LOGIN_FAIL`, `LOGIN_LOCKED`, `MFA_FAIL`, `LOGOUT`, `SESSION_EXPIRED`, `USER_INVITE`, `USER_ROLE_CHANGE`, `USER_DEACTIVATE`, `USER_REACTIVATE`, `USER_DELETE`, `PASSWORD_RESET_SENT`, `PASSWORD_SET`, `MFA_ENROLLED`, `MFA_RESET`.

**Success.** User logs in, lands on Firm Home; tokens refresh silently while they work.
**Failure.** Wrong email or password → 401 "Email or password is incorrect" (same message for both). Locked → 423 "Account locked for 15 minutes". Wrong MFA code → 401, counts towards lockout. Idle > 2 h → redirect to `/login?reason=expired` with "Your session expired". Deactivated → 401 and all sessions revoked.

### M2 — Client Directory

**What.** The three-level hierarchy Client → Holder → Account, each with a natural key used in the template. **Why.** The natural key ties Excel rows to database records; a wrong mapping puts data in the wrong account.

**Natural keys** (Client ID format agreed 16-Dec-2026; Holder and Account Codes as proposed).

| Key | Format | Example | Unique within |
|---|---|---|---|
| Client ID | `CCL-` + 6 digits (10 characters), assigned by IntelBook (the lowest number no client has ever had, so an ID entered for an existing client does not move the numbering) or entered for existing clients; never reused, including after a soft delete | `CCL-000012` | Firm |
| Holder Code | 2–12 chars, `A–Z 0–9 -`, uppercase | `RISHI`, `RRHUF` | Client |
| Account Code | 2–20 chars, `A–Z 0–9 -`, uppercase | `RRHUF-PMS-ARGA`, `RISHI-DMT-ZER` | Client |

**Requirements.**
- `ib_clients`: client_code (unique), name, client_type (`family`, `individual`, `corporate`, `trust`), status (`prospect`, `active`, `paused`, `closed`), onboarding_date, relationship_manager_id, risk_profile (`conservative`, `moderate`, `balanced`, `growth`, `aggressive`), default_benchmark_id, **data_version**, notes.
- `ib_client_business_lines`: client_id, business_line (`ria`, `pms`, `outer_pms`), category (`individual`, `non_individual`, `nri`): RIA allows `individual` / `non_individual`; PMS allows all three; Outer PMS has no category. One live row per client and line. Set when the client is created or edited in the portal; template columns for it are added to the Client sheet with the template writer (Phase 1 week 3, spec change needing research sign-off).
- `ib_holders`: client_id, **holder_code**, name, holder_type (`individual`, `huf`, `company`, `trust`, `llp`, `partnership`), relation (free text, e.g. "Self", "Spouse", "HUF of Rishi"), PAN (encrypted, §22.4), pan_last_four, date_of_birth, tax_status (`resident`, `nri`, `huf`, `company`, `trust`, `other`), kyc_status, notes.
- `ib_accounts`: client_id, holder_id, **account_code**, label, account_type (§9.4 list), provider, external_ref, depository, dp_id, currency, **is_advised**, product_id (nullable), sleeve, status (`active`, `closed`), opened_on, closed_on, notes.
- Clients, holders and accounts can be created via the template (Client / Holders / Accounts sheets) or in the portal (Admin, Analyst).
- Rows missing from an upload are shown as "Missing — mark inactive?" and never deleted.
- Soft delete only; deleted records appear only in Admin → Restore.
- Changing an Account Code or Holder Code is allowed only in the portal (Admin), audited, and the next template download carries the new code. Uploading an older file with the old code produces error E-206 (code not found).
- PAN: stored encrypted; last 4 shown as `XXXXXX1234`; full reveal is Admin-only and logged (`PAN_REVEAL`).

### M3 — Excel Template (IB-T1.0)

**What.** Generates the standard `.xlsx` workbook for a client: **blank** (onboarding), **pre-filled: current data** (corrections) or **pre-filled: next update** (monthly update). **Why.** The template is the main data-entry mechanism; it must be consistent, human-readable and machine-parseable.

**Requirements.** Full specification in §9. In summary:
- 19 visible sheets numbered 0–18 plus 2 hidden sheets (`_meta`, `_lists`).
- Colour convention: blue header = required, white header = optional, grey cells = system/read-only (locked).
- Dropdowns (Excel data validation) for every coded field, sourced from `_lists`.
- File name: `IntelBook_<ClientID>_<YYYY-MM-DD>_<mode>.xlsx` (mode = `blank`, `current`, `next`).
- Generated by openpyxl on the backend from committed data only. **No macros. No formulas except on the view-only `Summary` sheet.** Workbook author and last-modified-by properties set to "CREST".
- The spec is stored as JSON in `ib_template_versions.sheet_definitions` and drives both the writer and the reader, so the two can never drift.
- Template download is audited (`TEMPLATE_EXPORT`) because it contains client data.

### M4 — Upload and Import

**What.** Accepts an uploaded `.xlsx`, validates it, routes each row, computes a change set, presents the review screen, and commits or discards. **Why.** This is the most critical flow; a mistake here corrupts client data, so every safeguard runs before commit. Full pipeline in §10, rules in §11.

**Requirements.**
- `.xlsx` only (magic bytes `PK\x03\x04` + content type + OOXML structure); `.xlsm`, `.xls`, `.csv` rejected in Phase 1. Maximum 25 MB, maximum 20,000 data rows per file.
- Original file stored unchanged in Blob Storage (`ib-uploads/<client_code>/<yyyy>/<upload_id>.xlsx`) with SHA-256 hash.
- Processing runs in the worker (§20.5), not in the web request; the frontend polls status every 3 seconds.
- An upload stays in `review_required` for at most 14 days; after that it is auto-discarded (audited) so stale change sets cannot be committed.

### M5 — Holdings and Snapshots

**What.** Stores positions. A snapshot = all positions of one account as of one date; history = sequence of snapshots.

**Requirements.**
- `ib_snapshots`: account_id, as_of_date, version_num, source (`template`, `portal`, `migration`, `statement`), upload_id, status (`current`, `superseded`, `rolled_back`), supersedes_id, committed_by, committed_at, totals (invested_inr, market_value_inr, line_count).
- `ib_holding_lines`: full column list in §18.5 (quantity, avg cost, invested, price, market value in native currency and INR, FX, reported P&L/XIRR, advised flag, extras).
- Exactly one `current` version per (account, as_of_date) — enforced by a partial unique index.
- **Grouping rule**: rows from all holdings sheets (4–9) with the same Account Code + As-of Date form one snapshot. That snapshot must contain **the complete position list of that account on that date**.
- New date → new snapshot; positions in the previous snapshot but absent from the new one appear as **Removed** in review (sold/closed).
- Same date as an existing current snapshot → new version; old version becomes `superseded` (restorable by Admin).
- A row with Quantity = 0 means "closed"; it is not stored as a line (shown as Removed in review).
- In-portal edit of any field on a holding line: mandatory reason; creates a new snapshot version (copy of all lines with the edit applied); audit row with before/after JSON.
- **Source badge** on every number: Template upload (link to file and row), Portal edit (who, when, reason), Migration.
- `ib_pms_statement_summaries` stores PMS statement totals per account and date for tie-out (rule W-302).
- `ib_cash_flows` stores external flows per account (from the Cash Flows sheet or portal) for returns.

### M6 — Instrument Master

**What.** Master list of securities; ISIN is the primary identifier where one exists. Aliases store spelling variants and learned matches.

**Requirements.**
- `ib_instruments`: isin (unique where present), name, short_name, asset_class (§9.4), sub_class, nse_symbol, bse_code, amfi_code, ticker (US), exchange, country, currency, sector, crest_sector, mf_category, fund_house (from the AMFI list, or entered by an Admin), plan (`direct`/`regular`), option (`growth`/`idcw`), expense_ratio, status (`active`, `unverified`, `delisted`, `merged`), merged_into_id, verified_by/at, source.
- `ib_instrument_aliases`: instrument_id, alias_normalised, alias_type (`name`, `symbol`, `scheme_code`, `old_name`, `ticker`), confirmed_by, source_upload_id. Unique on (alias_normalised, alias_type).
- **Matching order** (§10.6): exact ISIN → exact NSE symbol / BSE code / AMFI code / ticker → exact normalised alias → fuzzy name (rapidfuzz `token_sort_ratio`) → manual pick or create.
- Unmatched instruments the user chooses to create are inserted with `status = unverified` on commit and appear in the data-steward queue.
- **Merge tool** (Admin): merge record A into B; all holding lines, views, prices and aliases of A are repointed to B in one transaction (where both have a current firm or client view, B keeps its own and A's becomes history); A becomes `merged` with `merged_into_id = B`; A's names become aliases of B; audited `INSTRUMENT_MERGE`. Reads follow the merge chain.
- Seeded in Phase 1 from the NSE equity list, BSE scrip master and AMFI scheme master (with ISINs); refreshed weekly from Phase 2.
- Changing an instrument's asset class is Admin-only and triggers a recompute for affected clients.

### M7 — Advisory Content

**What.** CREST-authored advisory content.

| Item | Table | Key fields | Scope |
|---|---|---|---|
| Firm view | `ib_firm_views` | instrument_id, view (`buy`, `accumulate`, `hold`, `reduce`, `sell`, `watch`, `avoid`), conviction (`high`/`medium`/`low`), target_price, rationale, effective_from, expires_on, superseded_by | Shared across all clients |
| Client view | `ib_client_views` | client_id, instrument_id, view, rationale, effective_from, superseded_by | Overrides the firm view for that client |
| Review note | `ib_review_notes` | client_id, theme, scope, observation ("what the data shows"), direction ("suggested direction"), priority, meeting_date, next_review_date, status (`open`, `discussed`, `actioned`, `closed`) | Per client |
| Action item | `ib_action_items` | client_id, title, detail, owner_user_id or owner_text, timing, due_date, review_note_id, priority, status (`not_started`, `in_progress`, `done`, `dropped`) | Per client |
| Allocation plan | `ib_allocation_plans` + `ib_allocation_plan_lines` | plan: client_id, plan_name, plan_date, version_num, status (`draft`, `active`, `superseded`). Line: product_id **or** asset_class, holder_id, account_id, target_amount_inr, target_pct, expected_return_pct, line_type (`new money`, `switch`, `rebalance`, `hold`), deployment_timeline, deploy_by_date, status (`planned`, `in_progress`, `deployed`, `dropped`) | Per client |
| Data request | `ib_data_requests` | client_id, item, requested_on, due_date, status (`open`, `pending_client`, `received`, `closed`), resolved_on | Per client; may appear in client reports as "Information still needed" |
| Reconciliation note | `ib_reconciliation_notes` | client_id, account_id, topic, related_sheet, discrepancy_type, note, resolution, resolved_at | **Internal only**; never in reports; hidden from Viewers |

**Requirements.**
- Phase 1: all items are stored from the template and listed/edited in simple tables on the client page.
- Phase 3: firm views board, action-plan board by status, plan vs actual (target vs current advised holdings per product/asset class, e.g. "ARGA ₹1 Cr planned by 10-Dec, not yet deployed").
- **Firm views** are written by Analysts and Admins (§31 item 8). An instrument has one current firm view; a change makes a new one. The view in force for a client is the client view, else the firm view while it has not expired.
- **Plan vs actual.** Only advised holdings count. A target % is a share of the client's total advised value. A target amount means, for `new money` and `switch`, the amount to be **added**: the rise in invested amount since the plan date; for `rebalance`, `hold` or no type, the **total** to be held. An account first recorded after the plan date counts as added, and is named. A line is `reached` within 1% of its amount (at least ₹1) or within 0.5 points of its %; where a line has both, the amount decides. Holdings without a cost make an added amount "not known"; cash and payables count at their value. Lines with exactly the same target share the actual: lines marked deployed first, then by deploy-by date. A line past its deploy-by date that is not reached is overdue, unless it is marked deployed or dropped or its amount is not known.
- **Boards across clients** show every open action and data request, and the finished ones of the last 30 days.
- **Concentration.** For each client, and for all clients together: single stock, sector and fund house, as shares of advised holdings with a positive value, without cash and payables. An Admin sets the limits (§18.10); 0 means no limit. A share above a limit is shown as a warning on the client's consolidated page and on `/advisory`; nothing is blocked.
- History: views use a `superseded_by` chain; status changes of notes, actions and plan lines are logged in the audit log with who/when. They are shown as a status history on the record; the reason of a change is shown to Analysts and Admins only.
- Allocation plan: Plan Name + Plan Date identifies one plan version; uploading a new Plan Date for the same name creates a new version and marks the previous one `superseded`. A client therefore has one active plan per name, the one with the newest date, from uploads and from the portal. A draft replaces nothing until it is made active, and a plan older than the active one can only be saved as a draft.
- Equity sheet column "CREST View" sets the **client view** for that instrument; firm views are maintained in the portal only.

### M8 — Products and Fees

**What.** CREST's products, client investments in them, and effective-dated fee schedules.

**Requirements.**
- `ib_products`: name (unique; adding, renaming or restoring a product is refused when another one has the same name apart from capitals and spacing, because the template finds a product by its name), business_line (`ria`, `pms`, `outer_pms`), product_type (`pms`, `offshore_fund`, `aif`, `mf`, `advisory`, `other`), manager, mandate, currency, inception_date, benchmark_id, status. Seeded: RIA Only (RIA, advisory); CREST Value Fund, Alpha Yield Fund (PMS, pms); Pinetree, Countercyclical, ARGA, Maximal, Alt, Others (Outer PMS). Maximal and Alt are PMS products; the types of Pinetree, Countercyclical and ARGA are confirmed by research (§31 item 4). "Others" is the catch-all for outside products not listed; an Admin may add more products to any line.
- `ib_product_navs`: product_id, nav_date, nav, source (Phase 2; from product statements or portal).
- `ib_client_investments`: account_id, product_id, start_date, end_date, committed_amount, subscribed_amount, currency, status (`committed`, `active`, `redeemed`).
- `ib_fee_schedules`: scope (`product_default`, `client_investment`, `crest_client`), scope_id, fee_party (`product_manager`, `crest`), operation_fee_pct, management_fee_pct, performance_fee_pct, hurdle_pct, high_water_mark, catch_up, crystallisation (`annual`, `on_exit`), effective_from, effective_to, approved_by, notes.
- **Resolution order** for a given account, product and date: `client_investment` (most specific) → `product_default`. CREST's own advisory fee for the client comes from `crest_client`. Only rows where `effective_from ≤ date < effective_to (or null)` apply.
- A fee change closes the old row (`effective_to = new effective_from`) and inserts a new one; history is shown on the account page.
- Phase 2 product page: total CREST AUM in the product, investing clients with amount, return and fee terms, NAV history, aggregate return.

### M9 — Analytics and Returns

**What.** Valuation and returns at every level. Full method in §12.

**Requirements.**
- Phase 1: entered values only; shows invested, current value, unrealised P&L, return on cost, each with the account's as-of date.
- Phase 2: marked value = quantity × daily price/NAV × FX; dashboards use marked value where a price exists and entered value otherwise, with a "price as of <date>" badge.
- Advised totals exclude non-advised accounts and non-advised holding lines (shown as a memo block).
- Returns engine is pure Python in `app/analytics/` (no database access), unit-tested against hand-calculated Excel cases.
- Every figure shows its method (`entered`, `marked`, `modified_dietz`, `twr_exact`, `xirr_estimated`, `xirr_exact`) and data quality (`exact`, `estimated`, `insufficient`). Reported figures are shown separately, labelled "Reported".
- Derived tables `ib_valuation_daily` and `ib_performance_cache` are fully recomputable from source tables. They are the only tables in which `ib_app` may delete rows.

### M10 — Reports and Exports

**What.** Client-facing PDF and Excel reports generated from IntelBook data, archived.

**Requirements.**
- Choose client, report date and sections → PDF (ReportLab) and/or Excel (values only, no formulas, sheets and workbook structure protected).
- Sections: Cover; Portfolio summary; Allocation by asset class, sleeve and holder; Holdings by account; Returns vs benchmark (Phase 2+); Advisory views and review notes; Action plan; Allocation plan vs actual (Phase 3); Information still needed (data requests); Held outside CREST advice (non-advised memo, optional, off by default); Disclaimer.
- On by default: Cover, Portfolio summary, Allocation, Holdings by account, Disclaimer. The Cover and the Disclaimer are in every report. The rest is chosen each time.
- Client views show the view and its date, not the rationale. In the action plan an IntelBook user is shown as "CREST". Review notes that are closed, dropped actions and received or closed data requests are left out. These sections keep no history, so they show the day the report is made and say so.
- Returns against the benchmark and Allocation plan against actual are off by default. A report with returns is not made while returns are being worked out. The plan section shows the active plans dated on or before the report date, without notes and expected returns. Firm views are never in a report.
- The summary names accounts with no holdings by the report date and accounts with old holdings, and says when holdings outside CREST advice are left out.
- Until compliance approves the disclaimer text, every page and sheet says "Draft: disclaimer pending approval". The text is part of the release.
- **Never included**: reconciliation notes, internal notes (including the Notes and Source of a holding), account numbers, audit data, source file links, user names other than the generating user, full PAN (last 4 only).
- Watermark/footer: "Prepared by CREST · as of <DD-MMM-YYYY> · generated by <user name> on <date>". **No AI/Claude watermark anywhere.** PDF metadata: author "CREST", creator "IntelBook", producer "IntelBook"; Excel properties: creator and last-modified-by "CREST".
- Every generated report is archived (`ib_reports`: client_id, report_date, sections, format, storage_path, file_hash, generated_by, generated_at) in Blob container `ib-reports` and listed on the client page and in Reports.
- Report branding and disclaimer text require compliance approval before first client use (§31 item 6).
- Reports are for distribution to clients and must be client-quality.

### M11 — Admin

**Requirements.**
- **Users**: list users (`ib_users`), invite, change role, deactivate/reactivate, delete permanently (rules in §5.1), resend invite, send reset link, reset MFA, revoke sessions.
- **Products and default fees**: create/edit products, default fee schedules.
- **Instrument master**: unverified queue (oldest first, with clients holding each), verify, edit, merge, manage aliases.
- **Template versions**: list versions, upload a new spec JSON, mark current. Old versions stay readable for uploads made with them while marked `accepted_for_upload`.
- **Settings**: all tolerances and thresholds in §18.10 with descriptions; every change audited (`SETTINGS_CHANGE`).
- **Audit-log viewer**: filter by user, event type, entity type, entity id, client, date range; export CSV (audited).
- **Restore**: soft-deleted records of every entity type and superseded snapshot versions; restore requires a reason.
- **Market-data status** (Phase 2): last run per source, rows loaded, failures, stale instruments; Admin can re-run a source for a date.

### M12 — Market Data (Phase 2)

Daily job at **19:30 IST** on NSE trading days, retry at 21:30 and 07:00 next day. Sources in §13. All sources implement a pluggable `PriceSource` interface (`fetch(date) → list[PriceRow]`). Results go to `ib_prices`, `ib_fx_rates`, `ib_benchmark_values`; each run is recorded in `ib_market_data_runs`. After loading, the job revalues current holdings (`ib_valuation_daily`) and refreshes `ib_performance_cache`. Failure of any source emails Admins and shows in Admin → Market data.

- NSE and BSE are tried again at 21:30 and 07:00 only while the day has not been loaded. AMFI runs every day at 23:00 and always again at 07:00, because some fund houses publish late.
- After an outage, and when downloads are first switched on, the worker loads the NSE and BSE days missing in the last 7 days, and the newest AMFI file.
- Admins are emailed when the last time of a day fails, or when a load an Admin asked for fails. When several days are caught up at once, that is one email per source; the page shows every day.
- The holiday list must be loaded before downloads are switched on, and every year after; otherwise each market holiday counts as a failed day.
- The schedule runs only while `IB_MARKET_DOWNLOADS` is true, which waits for the publishers' terms (§31 item 3). Until then files are loaded with `load-market-data`. Exchange rates, benchmark values and the yearly holiday list are always loaded that way until their sources are settled.

---

## 9. The IntelBook Excel Template (IB-T1.0)

### 9.1 Principles

- **One workbook per client**, one sheet per kind of data. The **sheet** tells IntelBook what the data is; the **Account Code** column tells it where the data belongs (account → holder → client).
- The same file is used for onboarding (blank) and updating (pre-filled).
- Human-friendly natural keys (Client ID, Holder Code, Account Code, ISIN). Advisory rows carry a system **ID** column so edits update rather than duplicate.
- **All amounts are in rupees (₹), not lakh or crore**, except where a header says otherwise (Allocation Plan Target Amount is in ₹ Cr). Headers state the unit.
- Dates are entered as Excel dates; text dates are accepted in `DD-MMM-YYYY`, `DD/MM/YYYY` and `YYYY-MM-DD`.
- Each holdings row carries its own **As-of Date**, so one upload can contain several month-ends (back-fill).
- Header row is row 1, frozen; data starts at row 2. Headers and system sheets are locked (sheet protection without password, to prevent accidental edits). Column order may not be changed; extra columns to the right are ignored with warning W-110.

### 9.2 Sheet list

| # | Sheet | Purpose | Applied on upload as |
|---|---|---|---|
| 0 | Instructions | Read-only help: how to fill, colour legend, allowed values, examples | Ignored |
| 1 | Client | Client master (one record, key/value layout) | Upsert client |
| 2 | Holders | Legal holders | Upsert by Holder Code |
| 3 | Accounts | Accounts per holder | Upsert by Account Code |
| 4 | Equity | Listed and unlisted stocks, including stocks inside PMS accounts | Holdings snapshot rows |
| 5 | Mutual Funds | MF holdings | Holdings snapshot rows |
| 6 | ETFs | Equity / gold / silver / international ETFs | Holdings snapshot rows |
| 7 | REITs & InvITs | Trust units | Holdings snapshot rows |
| 8 | Global & Offshore | US stocks, offshore funds, international ETFs held abroad | Holdings snapshot rows |
| 9 | Cash & Others | Bank balances, payables, FDs, bonds, other | Holdings snapshot rows |
| 10 | PMS Summary | PMS statement-level totals for tie-out | Upsert by Account + As-of Date |
| 11 | Cash Flows | Money in/out per account (optional, improves returns) | Upsert by Account + Date + Type + Amount |
| 12 | Products & Fees | Client investments in products + fee terms | Upsert investment; new fee row when terms change |
| 13 | Allocation Plan | CREST's plan for the client | Plan version by Plan Name + Plan Date |
| 14 | Review Notes | CREST review points | By ID |
| 15 | Action Plan | Actions and status | By ID |
| 16 | Data Requests | Items pending from the client | By ID |
| 17 | Notes & Reconciliation | Internal working notes | By ID |
| 18 | Summary | **View only**, generated on download (totals by account, sleeve, asset class; formulas allowed) | **Ignored** |
| — | `_meta` (hidden, locked) | Template version, Client ID, data_version, mode, exported_at, exported_by, checksum | Read for identification and stale check |
| — | `_lists` (hidden, locked) | Dropdown sources: this client's account codes and holder codes, products, sleeves, all enumerations below | Ignored |

### 9.3 Column specification

`R` = required. Type: `text`, `code` (dropdown), `date`, `num` (number), `int`, `pct` (percent: `12.5` or `12.5%` both mean 12.5%), `Y/N`. "Maps to" names the database column (§18).

**Sheet 1 — Client** (key in column A, value in column B)

| Field | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Client ID | R | code | `CCL-000000` format; must match `_meta` for pre-filled files | ib_clients.client_code |
| Client Name | R | text | ≤ 200 chars | name |
| Client Type | R | code | Family / Individual / Corporate / Trust | client_type |
| Relationship Manager | | code | Active IntelBook user list | relationship_manager_id |
| Risk Profile | | code | Conservative / Moderate / Balanced / Growth / Aggressive | risk_profile |
| Default Benchmark | | code | Benchmark list | default_benchmark_id |
| Onboarding Date | | date | Not in the future | onboarding_date |
| Status | R | code | Prospect / Active / Paused / Closed | status |
| Notes | | text | ≤ 2,000 chars | notes |

**Sheet 2 — Holders**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Holder Code | R | code | Format §M2; unique in sheet | ib_holders.holder_code |
| Holder Name | R | text | | name |
| Holder Type | R | code | Individual / HUF / Company / Trust / LLP / Partnership | holder_type |
| Relation | | text | e.g. Self, Spouse, Son, HUF | relation |
| PAN | | text | `AAAAA9999A`; 4th char consistent with Holder Type (P individual, H HUF, C company, T trust, F LLP/partnership) else W-121. **Pre-filled downloads show only `XXXXXX1234`; leaving the masked value unchanged keeps the stored PAN.** | pan_encrypted, pan_last_four |
| Date of Birth | | date | | date_of_birth |
| Tax Status | | code | Resident / NRI / HUF / Company / Trust / Other | tax_status |
| Notes | | text | | notes |

**Sheet 3 — Accounts**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Account Code | R | code | Format §M2; unique in sheet | ib_accounts.account_code |
| Holder Code | R | code | Must exist in Holders sheet or database (E-207) | holder_id |
| Account Label | | text | e.g. "Rishi — Zerodha demat" | label |
| Account Type | R | code | §9.4 | account_type |
| Provider | R | text | e.g. Zerodha, ICICI Direct, Kotak PMS, IndMoney, CAMS | provider |
| External Ref | | text | DP ID + client ID / PMS client code / folio / OFIN / broker account number. Stored in full; shown masked (last 4) to Viewers | external_ref |
| Depository | | code | NSDL / CDSL / — | depository |
| Currency | R | code | INR / USD / other ISO code | currency |
| Advised (Y/N) | R | Y/N | | is_advised |
| Product | | code | Product list; required when Account Type = PMS or Offshore Fund linked to a CREST product | product_id |
| Sleeve | | code | Sleeve list (editable by Admin) | sleeve |
| Status | R | code | Active / Closed | status |
| Opened On | | date | | opened_on |
| Closed On | | date | Required if Status = Closed | closed_on |
| Notes | | text | | notes |

**Common holdings columns (sheets 4–9)**: every holdings row has **Account Code (R)**, **As-of Date (R, not in the future — E-210)**, **Advised (Y/N)** (blank = inherit the account's value), **Source** (free text, e.g. "Zerodha holdings 31-Dec", "CREST AA report") and **Notes**. These map to the snapshot (account, as_of_date) and the line's `is_advised`, `source_text`, `notes`.

**Sheet 4 — Equity**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Instrument Name | R | text | | matching input; raw_name |
| ISIN | | text | 12 chars, valid format and check digit (E-220); leave blank if unknown | matching input |
| NSE Symbol / BSE Code | | text | | matching input |
| Listed (Y/N) | R | Y/N | N → instrument asset_class `unlisted_equity` | |
| Quantity | R | num | ≥ 0; 0 = closed | quantity |
| Avg Cost (₹) | | num | ≥ 0 | avg_cost |
| Invested (₹) | R | num | ≥ 0; if blank and Avg Cost given, computed = Qty × Avg Cost (info I-401) | invested_native / invested_inr |
| Current Price (₹) | | num | | price_native |
| Current Value (₹) | R | num | ≥ 0 (unlisted may be 0) | market_value_native / market_value_inr |
| Sector | | text | Stored on instrument if instrument has none | instrument.sector |
| CREST View | | code | Buy / Accumulate / Hold / Reduce / Sell / Watch / Avoid | ib_client_views |
| 1Y Return % (reported) | | pct | | extra.return_1y_reported |
| P/E (reported) | | num | | extra.pe_reported |

**Sheet 5 — Mutual Funds**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Scheme Name | R | text | | matching input |
| ISIN | | text | Valid ISIN | matching input |
| AMFI Code | | int | | matching input |
| Plan | | code | Direct / Regular | instrument.plan |
| Option | | code | Growth / IDCW | instrument.option |
| Category | | code | Large / Large & Mid / Mid / Small / Flexi / Multi / Focused / ELSS / Value / Index / Sectoral / Hybrid / Debt / Liquid / FoF / Other | instrument.mf_category |
| Folio | | text | | extra.folio |
| Units | R | num | ≥ 0, up to 8 decimals | quantity |
| Invested (₹) | R | num | | invested_inr |
| NAV (₹) | | num | | price_native |
| Current Value (₹) | R | num | | market_value_inr |
| XIRR % (reported) | | pct | | xirr_reported |
| Expense Ratio % | | pct | | instrument.expense_ratio |

**Sheet 6 — ETFs**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Symbol | | text | | matching input |
| Instrument Name | R | text | | matching input |
| ISIN | | text | | matching input |
| ETF Type | R | code | Equity / Gold / Silver / International / Debt / Other | instrument.sub_class |
| Quantity | R | num | | quantity |
| Avg Cost (₹) | | num | | avg_cost |
| LTP (₹) | | num | | price_native |
| Invested (₹) | R | num | | invested_inr |
| Current Value (₹) | R | num | | market_value_inr |
| Realised P&L (₹, reported) | | num | | realised_pnl_reported |

**Sheet 7 — REITs & InvITs**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Symbol | | text | | matching input |
| Instrument Name | R | text | | matching input |
| ISIN | | text | | matching input |
| Type | R | code | REIT / InvIT | instrument.asset_class |
| Quantity | R | num | | quantity |
| Avg Cost (₹) | | num | | avg_cost |
| LTP (₹) | | num | | price_native |
| Invested (₹) | R | num | | invested_inr |
| Current Value (₹) | R | num | | market_value_inr |
| Distribution per Unit, TTM (₹) | | num | | extra.distribution_ttm |

**Sheet 8 — Global & Offshore**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Instrument Name | R | text | | matching input |
| ISIN / Ticker | | text | | matching input |
| Type | R | code | US Stock / Offshore Fund / International ETF / Other | instrument.asset_class |
| Quantity / Shares | R | num | up to 8 decimals | quantity |
| Avg Cost (native) | | num | | avg_cost |
| Price / NAV (native) | | num | | price_native |
| Invested (native) | R | num | | invested_native |
| Current Value (native) | R | num | | market_value_native |
| Currency | R | code | ISO code, e.g. USD | currency |
| FX Rate to INR | R | num | INR per 1 unit; > 0 | fx_rate → invested_inr, market_value_inr = native × fx_rate |
| Subscription Date | | date | Offshore funds | extra.subscription_date |

**Sheet 9 — Cash & Others**

| Column | R | Type | Rule | Maps to |
|---|---|---|---|---|
| Description | R | text | e.g. "PMS bank balance", "Management fee payable" | instrument (cash/payable lines use one instrument per type + description alias) |
| Type | R | code | Bank Balance / Payable / FD / Bond / NPS / Other | asset_class (`cash`, `payable`, `fd`, `bond`, `nps`, `other`) |
| Invested (₹) | | num | | invested_inr |
| Current Value (₹) | R | num | **Payables are entered as negative numbers** (or positive with Type = Payable; stored negative) | market_value_inr |
| Currency | | code | default INR | currency |
| Maturity Date | | date | FD/Bond | extra.maturity_date |
| Rate % | | pct | FD/Bond coupon | extra.rate |

**Sheet 10 — PMS Summary**

| Column | R | Type | Maps to (ib_pms_statement_summaries) |
|---|---|---|---|
| Account Code | R | code | account_id |
| As-of Date | R | date | as_of_date |
| Product | R | code | product_id |
| Equity Cost (₹) | | num | equity_cost |
| Equity Value (₹) | | num | equity_value |
| Cash Balance (₹) | | num | cash_balance |
| Payables (₹) | | num | payables (stored negative) |
| Total Portfolio Value (₹) | R | num | total_value |
| Realised Gain (₹, reported) | | num | realised_gain_reported |
| Income (₹, reported) | | num | income_reported |
| Reported Return % | | pct | return_reported |
| Return Period | | text | return_period_text (e.g. "Since inception", "FYTD") |
| Source | | text | source_text |

**Sheet 11 — Cash Flows** (optional)

| Column | R | Type | Rule |
|---|---|---|---|
| Account Code | R | code | |
| Date | R | date | Not in the future |
| Type | R | code | Deposit / Withdrawal / Fee / Dividend / Distribution / Interest / Tax |
| Amount | R | num | Positive number; direction comes from Type |
| Currency | R | code | |
| FX Rate to INR | | num | Required if Currency ≠ INR |
| Notes | | text | |

External flows for returns: Deposit (+), Withdrawal (−). Fee, Dividend, Distribution, Interest and Tax are internal unless paid out of the account (Phase 4 transactions handle that precisely).

**Sheet 12 — Products & Fees**

| Column | R | Type | Maps to |
|---|---|---|---|
| Account Code | R | code | ib_client_investments.account_id |
| Product | R | code | product_id |
| Start Date | R | date | start_date |
| End Date | | date | end_date |
| Committed Amount (₹) | | num | committed_amount |
| Subscribed Amount (₹) | | num | subscribed_amount |
| Operation Fee % | | pct | ib_fee_schedules (scope client_investment, fee_party product_manager) |
| Management Fee % | | pct | Same as above |
| Performance Fee % | | pct | Same as above |
| Hurdle % | | pct | Same as above |
| High-Water Mark (Y/N) | | Y/N | Same as above |
| CREST Fee % | | pct | ib_fee_schedules (scope crest_client, fee_party crest) |
| Effective From | R | date | effective_from |
| Notes | | text | |

Blank fee columns mean "use product default". If the fee values differ from the currently effective row, a new fee row starts at Effective From (shown as Updated in review).

**Sheet 13 — Allocation Plan**

| Column | R | Type | Maps to |
|---|---|---|---|
| Plan Name | R | text | ib_allocation_plans.plan_name |
| Plan Date | R | date | plan_date |
| Product / Asset Class | R | code | product_id or asset_class (list contains both, grouped) |
| Holder Code | | code | holder_id |
| Account Code | | code | account_id |
| Target Amount (₹ Cr) | | num | target_amount_inr (× 1,00,00,000) |
| Target % | | pct | target_pct |
| Expected Return % | | pct | expected_return_pct |
| Type | | code | New money / Switch / Rebalance / Hold |
| Deployment Timeline | | text | deployment_timeline |
| Deploy By | | date | deploy_by_date |
| Status | | code | Planned / In progress / Deployed / Dropped |
| Notes | | text | |

At least one of Target Amount or Target % is required (E-230). Target % of one plan should total 100% (W-231 if not, ±0.5%).

**Sheet 14 — Review Notes**: ID (system, grey), Theme (R), Scope, What the Data Shows, Suggested Direction, Priority (High/Medium/Low), Meeting Date, Next Review Date, Status (Open/Discussed/Actioned/Closed).

**Sheet 15 — Action Plan**: ID (system), Action (R), Detail, Owner (user list or free text), Timing, Due Date, Linked Review ID, Priority, Status (R: Not started/In progress/Done/Dropped).

**Sheet 16 — Data Requests**: ID (system), Item (R), Requested On, Due Date, Status (R: Open/Pending client/Received/Closed), Resolved On.

**Sheet 17 — Notes & Reconciliation**: ID (system), Topic (R), Account Code, Related Sheet, Discrepancy Type (Missing data / Value mismatch / Double count / Identity / Other), Note (R), Resolution, Resolved On.

**Sheet 18 — Summary**: totals per account (invested, current value, P&L, as-of date, advised), per sleeve, per asset class, advised vs memo. Built with formulas over sheets 4–9 for the analyst's convenience. **Never read on upload.**

**`_meta`**: `template_version` (IB-T1.0), `client_code`, `data_version`, `mode` (blank/current/next), `exported_at` (UTC ISO), `exported_by` (user id), `spec_checksum` (SHA-256 of the spec JSON), `file_nonce`.

### 9.4 Enumerations (dropdown values → stored values)

| List | Values |
|---|---|
| Account Type | Demat → `demat`; PMS → `pms`; MF Platform → `mf_platform`; MF Folio → `mf_folio`; ETF Demat → `etf_demat`; Offshore Fund → `offshore_fund`; US Broker → `us_broker`; AIF → `aif`; Bank → `bank`; NPS → `nps`; Bonds → `bond`; FD → `fd`; Other → `other` |
| Asset class (instrument) | `equity`, `unlisted_equity`, `mutual_fund`, `etf`, `reit`, `invit`, `us_equity`, `offshore_fund`, `aif`, `bond`, `fd`, `nps`, `cash`, `payable`, `structured`, `other` |
| Sheet → allowed asset classes | Equity: equity, unlisted_equity · Mutual Funds: mutual_fund · ETFs: etf · REITs & InvITs: reit, invit · Global & Offshore: us_equity, offshore_fund, etf (foreign), other · Cash & Others: cash, payable, fd, bond, nps, other |
| Views | Buy, Accumulate, Hold, Reduce, Sell, Watch, Avoid |
| Sleeves (initial) | Core Equity, PMS, Mutual Funds, ETFs & Commodities, REITs & InvITs, Global, Debt & Cash, Alternatives, Unlisted |

### 9.5 Download options

| Option | Use | Content |
|---|---|---|
| **Blank** | Onboard a new client | Empty sheets; `_lists` filled with global lists; Client sheet pre-filled with Client ID if the client was created in the portal first |
| **Pre-filled: current data** | Correct anything | Client, holders (PAN masked), accounts; the **current version of the latest snapshot** of every active account; PMS summaries, cash flows of the last 24 months, products & fees currently effective, latest allocation plan, all non-archived advisory rows with IDs |
| **Pre-filled: next update** | Monthly / periodic update | As "current", but holdings rows copied forward with **As-of Date cleared** (must be filled, E-201) and Current Price / Current Value kept as a reference in grey comment; PMS Summary and Cash Flows sheets empty |

Download is available to Admin and Analyst. The file is generated on request and streamed directly (not stored), and the download is audited.

### 9.6 How each sheet is applied on commit

| Sheet type | Rule |
|---|---|
| Client / Holders / Accounts | Upsert by natural key. Rows in the database but **missing from the file are never deleted**: shown as "Missing — mark inactive?" (unchecked by default). |
| Holdings sheets 4–9 | Rows grouped by (Account Code, As-of Date) across all six sheets = one snapshot containing the account's full position list. New date → new snapshot (positions not listed shown as Removed). Same date as a current snapshot → new version, old one `superseded`. Accounts with no rows → untouched ("not updated in this upload"). Two lines for the same instrument in one account + date → E-240 (merge them in Excel). |
| PMS Summary | Upsert by (account, as_of_date); used for tie-out W-302. |
| Cash Flows | Upsert by (account, date, type, amount, currency); a row missing from the file is shown as Missing (unchecked). |
| Products & Fees | Upsert investment by (account, product, start_date); fee change → new effective-dated row. |
| Allocation Plan | Plan Name + Plan Date = one plan version (lines replaced as a whole). |
| Review Notes / Action Plan / Data Requests / Notes & Reconciliation | ID → update; no ID → create; IDs in the database missing from the file → "Missing — archive?" (unchecked). An ID that belongs to another client → E-250. |
| Equity "CREST View" | Creates or supersedes the client view for that instrument. |
| Summary, Instructions, `_lists` | Ignored. |

### 9.7 Template versioning

- `IB-T1.0` is the first frozen spec. Minor additions that older files can still satisfy (new optional column) → `IB-T1.1`, older files remain `accepted_for_upload`. Breaking changes (renamed/removed/required column) → `IB-T2.0`; older files rejected with E-101 and a link to download the new template.
- The spec JSON lists for each sheet: name, columns (header, key, type, required, enum list, unit, maps_to), sheet role and apply rule. Writer, reader, Instructions sheet and validation messages are all generated from it.

---

## 10. Upload and Import Pipeline

### 10.1 Upload states

```
uploaded ─► processing ─► review_required ─► committing ─► committed
                │                │                 │
                ▼                ▼                 ▼
              failed          discarded      review_required (on conflict / error, nothing written)
```

`review_required` also covers "has errors": commit is disabled until a corrected file is uploaded (new upload) — the review screen still shows everything. Uploads left in `review_required` for 14 days since the file was last read (`upload_review_expiry_days`) move to `discarded` (reason "expired").

### 10.2 Steps

| # | Step | Detail | On problem |
|---|---|---|---|
| 1 | Receive | Size ≤ 25 MB, extension `.xlsx`, magic bytes, ZIP structure contains `xl/workbook.xml`, no `vbaProject.bin` | 400 before storage (E-001/E-002/E-003) |
| 2 | Store | Write to Blob `ib-uploads/…`, compute SHA-256, insert `ib_uploads` (status `uploaded`), audit `UPLOAD_SUBMITTED`, enqueue job | Blob unavailable → 503, nothing stored |
| 3 | Duplicate check | Same SHA-256 already uploaded for this client | W-001 (acknowledge to continue) |
| 4 | Structure check | `_meta` readable; template version known and accepted; required sheets and headers present in the right order | E-101 / E-102 / E-103 → status `review_required` with errors only |
| 5 | Identify client | Client ID from `_meta` and Client sheet must agree (E-104). Existing → update. Unknown → "Create new client CCL-xxxxxx?" decision (Analyst/Admin) | |
| 6 | Stale-file check | `_meta.data_version` < client's current data_version → W-002 "This file was downloaded before <user>'s change at <time>". Analyst must re-download, or an Admin overrides with a reason (audited `STALE_OVERRIDE`) | Commit blocked until resolved |
| 7 | Read and normalise | openpyxl `read_only=True, data_only=True` (cached values only; formulas never executed). Normalise: trim, collapse spaces, Unicode NFKC; numbers accept `1,23,456.78`, `1,234,567.78`, `(1,234)` = −1234, `₹`, `%`, `-`/blank = empty; Excel serial dates and text dates; `#REF!`/`#N/A`/`#VALUE!` → E-205 | Errors per cell |
| 8 | Route | Account Code → account (from Accounts sheet in the file first, then database) → holder → client. Code belonging to another client → E-208 | |
| 9 | Match instruments | §10.6 | Decisions needed |
| 10 | Cross-check | Instrument asset class vs sheet (W-310); Listed=N vs exchange-listed instrument (W-311); currency vs account currency (W-312) | |
| 11 | Validate | All rules in §11 | |
| 12 | Change set | Compare against current data **at data version V** (stored as `processed_against_version`). Row results: `added`, `updated` (field-level old → new), `unchanged`, `removed` (holdings), `missing` (master/advisory). Totals per account before → after | |
| 13 | Review | Status `review_required`; audit `UPLOAD_PROCESSED` | |
| 14 | Commit or discard | §10.7 | |

### 10.3 Review screen

- **Summary bar**: client name and ID (large, to prevent wrong-client commits), file name, uploaded by/at, template version, e.g. "3 accounts updated · 47 holdings changed · 2 notes added · 4 warnings · 0 errors".
- **Per-account totals**: invested, current value, P&L — before → after, with change and % change.
- **Tabs per sheet** with filters Added / Updated / Removed / Missing / Unchanged. Updated cells show old value struck through and new value highlighted.
- **Instrument matches**: list of rows needing a decision (confirm suggestion, pick from top 3 candidates, search, or create new instrument) — §10.6.
- **Warnings**: each with an acknowledge checkbox; "Acknowledge all of this type" button with a confirmation.
- **Errors**: sheet, row, column, message; **Download file with errors highlighted** (same workbook, red fill + cell comment on each bad cell).
- **Missing items**: per item, a checkbox "mark inactive / archive" (unchecked by default).
- **Commit** enabled only when: 0 errors, all warnings acknowledged, all instrument decisions made, stale-file check passed or overridden. **Discard** asks for an optional reason.

### 10.4 Number and unit safeguards

- **Lakh detection**: if a holding's Current Value differs from the previous snapshot by a factor of ~10⁵ (between 50,000× and 200,000×, or the inverse) → W-305 "Value looks like it was entered in lakh".
- **Quantity × Price**: |Qty × Price − Current Value| / Current Value > 1% → W-301 (only when both Qty and Price are given).
- **Invested sanity**: Invested = 0 with Current Value > 0 for a listed instrument → W-306.

### 10.5 Snapshot change logic (per account + as-of date)

1. Let P = current snapshot for (account, as_of_date) if it exists, else the latest current snapshot with an earlier date.
2. For each instrument in the new rows: not in P → Added; in P with any differing field → Updated; identical → Unchanged.
3. Instruments in P but not in the new rows (or with Quantity = 0) → Removed.
4. If P has the **same** date, commit creates version n+1 and supersedes P. If P has an earlier date, commit creates a new snapshot version 1 and P stays current for its own date.

### 10.6 Instrument matching

| Step | Method | Result |
|---|---|---|
| 1 | ISIN exact (after format check) | Matched (method `isin`) |
| 2 | NSE symbol / BSE code / AMFI code / US ticker exact | Matched (`code`) |
| 3 | Normalised name exact in aliases (lowercase, no punctuation, words "ltd", "limited", "fund", "plan", "option", "growth", "direct" standardised) | Matched (`alias`) |
| 4 | Fuzzy: rapidfuzz `token_sort_ratio` against instruments of the sheet's allowed asset classes | Score ≥ `fuzzy_auto_threshold` (90): suggested, needs one-click confirm (W-320). 75–89 (`fuzzy_candidate_threshold`): top 3 candidates shown, user must pick (decision D-321). < 75: no candidate (decision D-322) |
| 5 | User decision | Pick an existing instrument (search), or **create new** (name, asset class, ISIN optional) → inserted as `unverified` on commit |

Every confirmed decision saves an alias (type `name`) on commit, so the same spelling matches automatically next time. Matching decisions never require re-uploading the file; they are made on the review screen.

### 10.7 Commit algorithm

```
BEGIN (SERIALIZABLE not required; row locks below)
  SELECT … FROM ib_clients WHERE id = :client FOR UPDATE
  IF client.data_version <> upload.processed_against_version
       → ROLLBACK; 409 "Data changed since this review. Re-run checks."  (button re-processes the same file)
  IF upload.status <> 'review_required' OR errors > 0 OR unacknowledged warnings > 0
       → ROLLBACK; 409
  apply in order: client → holders → accounts → instruments (new, unverified) → aliases
                  → products & fees → snapshots + holding lines → PMS summaries → cash flows
                  → allocation plans → views → notes / actions / data requests / reconciliation notes
                  → missing items the user ticked (soft delete / archive)
  write ib_audit_log: one UPLOAD_COMMITTED row + one row per changed entity (batch_id = upload_id)
  UPDATE ib_clients SET data_version = data_version + 1
  UPDATE ib_uploads SET status = 'committed', committed_by, committed_at
COMMIT
enqueue job: recompute valuations and returns for affected accounts from MIN(as_of_date)
```

Two uploads for the same client can both be in review; whichever commits first wins and the other gets the 409 conflict above and must re-run checks.

---

## 11. Business Rules and Validations

All rules have a stable code; messages are shown with sheet, row and column. **Errors** block commit and must be fixed in the file (new upload). **Warnings** must be acknowledged. **Decisions** are made on the review screen. **Info** needs no action. Thresholds are settings (§18.10).

### 11.1 File and structure

| Code | Level | Rule | Message |
|---|---|---|---|
| E-001 | Error | Not an `.xlsx` / wrong magic bytes | "Only .xlsx files made from the IntelBook template can be uploaded." |
| E-002 | Error | File > 25 MB or > 20,000 data rows | "File is too large (max 25 MB / 20,000 rows)." |
| E-003 | Error | Contains macros (`vbaProject.bin`) | "Macro-enabled files are not accepted." |
| W-001 | Warning | Same file (SHA-256) already uploaded for this client | "This exact file was uploaded on <date> by <user>." |
| W-002 | Warning (Admin override only) | Stale file | "This file was downloaded before <user>'s update at <time>. Re-download, or ask an Admin to override." |
| E-101 | Error | Template version unknown or no longer accepted | "Template version <X> is not supported. Please download a new template." |
| E-102 | Error | Required sheet missing or renamed | "Sheet '<name>' is missing." |
| E-103 | Error | Required column missing, renamed or moved | "<Sheet>: column '<header>' is missing or out of order." |
| E-104 | Error | Client ID in Client sheet ≠ `_meta` | "Client ID in the Client sheet (<A>) does not match this file (<B>)." |
| W-110 | Warning | Extra columns present | "<Sheet>: extra columns will be ignored: <list>." |
| D-105 | Decision | The Client ID is not in IntelBook (asked once the file has no errors) | "Create new client <X>? No client has this ID yet. If you confirm, IntelBook creates it from the Client sheet and checks the rest of the file against it." |
| E-299 | Error | More than 1,000 problems, and errors, decisions or suggested instruments are among those not listed | "<N> more problems in this file are not listed: <codes>." |
| W-299 | Warning | More than 1,000 problems, and only warnings and notes are not listed. Acknowledged on every run | "<N> more warnings and notes are not listed: <codes>." |
| I-299 | Info | More than 1,000 problems, and only notes are not listed | "<N> more notes are not listed: <codes>." |

### 11.2 Field rules

| Code | Level | Rule | Message |
|---|---|---|---|
| E-201 | Error | Required field empty | "<Sheet> row <N> col <X>: <Field> is required." |
| E-202 | Error | Number expected | "<Sheet> row <N> col <X>: expected a number, got '<value>'." |
| E-203 | Error | Invalid date | "<Sheet> row <N> col <X>: invalid date '<value>'. Use DD-MMM-YYYY." |
| E-204 | Error | Value not in dropdown list | "<Sheet> row <N> col <X>: '<value>' is not a valid option. Allowed: <list>." |
| E-205 | Error | Excel error value in a cell | "<Sheet> row <N> col <X>: cell contains <#REF!>." |
| E-206 | Error | Account Code not found (file or database) | "<Sheet> row <N>: Account Code '<X>' not found. Add it to the Accounts sheet first." |
| E-207 | Error | Holder Code not found | "Accounts row <N>: Holder Code '<X>' not found. Add it to the Holders sheet first." |
| E-208 | Error | Code belongs to another client | "<Sheet> row <N>: '<X>' belongs to another client." |
| E-209 | Error | Negative value where not allowed (quantity, invested, NAV, FX) | "<Sheet> row <N> col <X>: must not be negative." |
| E-210 | Error | As-of Date / flow date in the future | "<Sheet> row <N>: date <X> is in the future." |
| W-211 | Warning | As-of Date older than `max_snapshot_age_days` (370) | "<Sheet> row <N>: As-of Date <X> is more than a year old." |
| E-212 | Error | Duplicate key in Holders/Accounts sheet | "<Sheet>: '<code>' appears twice (rows <a>, <b>)." |
| E-213 | Error | Code format invalid | "<Sheet> row <N>: '<X>' is not a valid <Holder/Account> Code." |
| E-214 | Error | PAN format invalid | "Holders row <N>: PAN '<X>' is not valid." |
| W-121 | Warning | PAN 4th character does not match Holder Type | "Holders row <N>: PAN type does not match Holder Type <T>." |
| E-215 | Error | Closed On missing for a closed account | "Accounts row <N>: Closed On is required when Status = Closed." |
| E-216 | Error | PMS account with no product, in the file or in IntelBook | "Accounts row <N>: Product is required for a PMS account." |
| E-217 | Error | Status = Active with a Closed On date. A closed account is reopened in the portal, because a blank cell never erases its date | "Accounts row <N>: an Active account cannot have a Closed On date. Set Status to Closed, or clear the date." / "Accounts row <N>: this account is closed in IntelBook. Reopen it in the portal first." |
| E-218 | Error | Opened On or Closed On in the future, or Closed On before Opened On | "Accounts row <N>: Closed On <X> is in the future." / "Accounts row <N>: Closed On is before Opened On." |
| E-219 | Error | Product not in the product list (Accounts, PMS Summary, Products & Fees) | "<Sheet> row <N>: product '<X>' is not in IntelBook. Choose one from the list, or ask an Admin to add it." |
| E-220 | Error | ISIN fails format or check digit | "<Sheet> row <N>: ISIN '<X>' is not valid. Leave blank if unknown." |
| E-221 | Error | New Products & Fees row for a product that is closed in IntelBook. Rows of existing investments are accepted | "Products & Fees row <N>: product '<X>' is closed in IntelBook. Ask an Admin to reopen it, or remove the row." |
| E-222 | Error | End Date before Start Date | "Products & Fees row <N>: End Date is before Start Date." |
| E-223 | Error | A fee or the hurdle is below 0 or above 100 | "Products & Fees row <N> col <X>: must be between 0 and 100." |
| E-224 | Error | A fee changed, but Effective From is not after the start of the current fee terms | "Products & Fees row <N>: Effective From must be after <date>, when the current fee terms start." |
| E-230 | Error | Allocation line without Target Amount and Target % | "Allocation Plan row <N>: give a Target Amount or a Target %." |
| W-231 | Warning | Plan Target % total ≠ 100% (±0.5) | "Plan '<name>' targets add up to <X>%." |
| E-240 | Error | Same instrument twice for one account + date | "<Sheet> rows <a>, <b>: <instrument> appears twice for <account> on <date>. Combine them." |
| E-241 | Error | Two or more PMS Summary rows for one account and date | "PMS Summary rows <a>, <b>: two summaries for <account> on <date>. Keep one." |
| E-242 | Error | Two or more Products & Fees rows for one account, product and Start Date | "Products & Fees rows <a>, <b>: <account> in '<product>' from <date> appears twice. Keep one." |
| E-250 | Error | Advisory ID belongs to another client or does not exist | "<Sheet> row <N>: ID <X> is not a record of this client." |
| E-260 | Error | FX Rate missing or ≤ 0 for non-INR row | "<Sheet> row <N>: FX Rate to INR is required for <CCY>." |

E-216 to E-219, E-221 to E-224 and E-242 are reported only for rows that add or change something: a row that is as IntelBook has it is never refused.

### 11.3 Holdings, tie-out and reasonableness

| Code | Level | Rule | Message |
|---|---|---|---|
| W-301 | Warning | Qty × Price differs from Current Value by > `qty_price_tolerance_pct` (1%) | "<Sheet> row <N>: Qty × Price = <X> differs from Current Value <Y> by <Z>%." |
| W-302 | Warning | PMS account: sum of Equity + Cash & Others lines differs from PMS Summary Total by > `pms_tieout_tolerance_pct` (0.5%) **and** > `pms_tieout_tolerance_abs_inr` (₹1,000) | "Account <X>: holdings total <A> differs from PMS Summary <B> by <C>. Check for double counting or missing cash lines." |
| W-303 | Warning | Line value moved > `value_move_warning_pct` (20%) vs previous snapshot | "<Sheet> row <N>: <instrument> value changed by <X>% since <date>." |
| W-304 | Warning | Position present in previous snapshot is missing (Removed) | "<Account>: <instrument> was in the <date> snapshot and is not in this file (will be shown as sold)." |
| W-305 | Warning | Value looks 10⁵× off (lakh) | "<Sheet> row <N>: value looks like it was entered in lakh." |
| W-306 | Warning | Invested = 0 with Current Value > 0 (listed) | "<Sheet> row <N>: Invested is 0." |
| W-307 | Warning | Account total moved > `account_move_warning_pct` (30%) | "Account <X>: total value changed by <Y>%." |
| W-308 | Warning | Same ISIN held in two accounts of this client (informational overlap) | "<instrument> is held in <A> and <B>. Overlap is tracked." |
| W-309 | Warning | Same instrument, same holder, different avg cost across accounts | "<instrument>: average cost differs between <A> (<x>) and <B> (<y>)." |
| W-310 | Warning | Instrument asset class not allowed on this sheet | "<Sheet> row <N>: '<X>' is a <class>. Did you mean the <Sheet> sheet?" |
| W-311 | Warning | Listed = N but instrument is exchange-listed | "<Sheet> row <N>: <X> is listed on <exchange>." |
| W-312 | Warning | Line currency ≠ account currency | "<Sheet> row <N>: currency <C1> differs from account currency <C2>." |
| W-313 | Warning | FX rate differs > `fx_deviation_pct` (2%) from that day's reference rate (Phase 2) | "<Sheet> row <N>: FX rate <X> differs from reference <Y> by <Z>%." |
| W-314 | Warning | Non-advised line inside an advised account | Informational: "<N> non-advised lines in advised account <X>." |
| I-401 | Info | Invested derived from Qty × Avg Cost | — |

### 11.4 Instrument decisions

| Code | Level | Rule |
|---|---|---|
| W-320 | Warning | Fuzzy match ≥ 90 — confirm the suggestion |
| D-321 | Decision | Fuzzy score 75–89 — pick one of the top 3 candidates or search |
| D-322 | Decision | No candidate — pick an existing instrument or create a new (unverified) one |
| W-323 | Warning | Matched instrument is `unverified` or `delisted` |
| D-324 | Decision | ISIN matches an instrument whose name is very different (score < 60) — confirm it is the same security |

### 11.5 Other business rules

- **Advisory**: ID → update, no ID → create, missing → "archive?" (unchecked). Status changes logged. Firm view shared across clients; client view overrides for that client. Allocation plan version = Plan Name + Plan Date.
- **Fees**: resolution `client_investment` → `product_default`; CREST fee from `crest_client`; every change is a new effective-dated row.
- **Soft delete**: every delete sets `is_deleted`, `deleted_at`, `deleted_by`, `deleted_reason`; deleted records are hidden everywhere except Admin → Restore. Deleting a holder is blocked while it has active accounts; deleting an account is blocked while it has a current snapshot with lines (close the account instead).
- **Audit log** is append-only (§22.6).
- **Data version** increases by 1 on every commit and every in-portal edit of that client's data.

---

## 12. Valuation and Returns

### 12.1 Valuation

- An account's holdings on date D = the **current version of its latest snapshot with as_of_date ≤ D**.
- **Entered value** (from the template) is always kept on the line.
- **Marked value** (Phase 2) = quantity × close price (or NAV) on the latest price date ≤ D × FX (INR per unit, latest ≤ D). A rate older than the snapshot is not used: the entered value stays. A rate older than `stale_price_days` is flagged like a price. Used where a price exists and the price date is ≥ the snapshot date; otherwise the entered value is used. Price older than `stale_price_days` (5 trading days) → "stale price" flag.
- Lines of the sheet Cash & Others carry no quantity and keep the entered value. AMFI values are used for mutual funds only, not for listed funds.
- **Splits and bonus issues.** Quantities change only with an upload, so a price fall of more than 20% may be a split or a bonus issue rather than a loss. When a price is more than 20% below the price before it from the same source (any source of that day), or the first price from the snapshot date on is more than 20% below the entered value, the entered value stays and the holding is marked "check for split or bonus" until the next snapshot of that account. A real fall of that size shows too high a value until then; a small bonus issue (1 share for 4 or fewer) may not be noticed, nor a split before the first loaded price when the price had risen a lot since the snapshot. A rise is not checked.
- Marked values are worked out when a page is read; `ib_valuation_daily` serves returns and charts. Measured with a year of prices: about 0.3 s for a client with 950 holdings, 0.8 to 1.1 s with 4,700, which is above the 500 ms of §25.1 for such a large client only.
- The account page and the snapshot history show the values as entered; the overview, consolidated holdings and reports show marked values and say how many holdings have a market price.
- Instruments without public prices (offshore funds, unlisted, PMS cash, FDs, bonds) use the entered value, or the product NAV × units for offshore funds once product NAVs are loaded, with a "price as of <date>" badge.
- Client totals show each account's as-of date. Advised total = sum over advised accounts of advised lines; everything else is memo.
- Payables are negative values and reduce totals.

### 12.2 Return measures

| Measure | Snapshot mode (Phases 1–3) | Transaction mode (Phase 4+) |
|---|---|---|
| Unrealised P&L | Market value − invested | Same, from tax lots |
| Return on cost | (Market value − invested) / invested | Same |
| Period return (MTD, QTD, FYTD, YTD, FY quarters, FY, calendar year, 1M, 3M, 6M) | Modified Dietz per sub-period, chain-linked (Phase 2) | True TWR, sub-periods broken at each external flow |
| 1Y / 3Y / 5Y / since inception | Chain-linked; annualised only when the period > 365 days | Same |
| XIRR (money-weighted) | Estimated, labelled "estimated" (Phase 2) | Exact |
| Gross vs net of fees | Estimated from fee schedules | Actual fee transactions |
| vs Benchmark | Benchmark TRI return over the same dates; excess = portfolio − benchmark | Same |
| Currency | INR; native-currency return also shown for USD holdings | INR cost at each purchase date's FX |

Levels: holding, account, holder, sleeve, asset class, client (advised only), product (all investing clients), firm.

### 12.3 Formulas

**Sub-periods.** Between consecutive valuation dates t₀ < t₁ (snapshot dates in Phase 1; month-ends and snapshot dates from `ib_valuation_daily` in Phase 2):

```
Modified Dietz:   R = (EV − BV − CF) / (BV + Σ wᵢ · CFᵢ)
                  wᵢ = (t₁ − dᵢ) / (t₁ − t₀)         (days; flow dᵢ assumed at end of day)
                  CF = Σ CFᵢ   (deposits +, withdrawals −, external flows only)
Chain-linking:    R_period = Π (1 + R_k) − 1
Annualising:      R_ann = (1 + R_period)^(365 / days) − 1     only if days > 365
```

**Flows when the Cash Flows sheet is empty.** CF is estimated as Δinvested = invested(t₁) − invested(t₀), assumed at the mid-point (w = 0.5), and the result is labelled `estimated`.
- Invested falls by the cost of what was sold, but its market value left: a negative Δinvested is multiplied by BV / invested(t₀). So a full exit (invested falls to 0) takes out BV. EV = 0 with invested unchanged is a loss of 100%; EV = 0 with invested only partly down → null.
- When Δinvested is not 0 the result carries the caution "flows estimated — less reliable": a switch at a gain looks like new money.

**Flows recorded before their holdings.** A valuation made from holdings older than a recorded flow (snapshot date < flow date ≤ valuation date) misses that flow and is not used. A period that needs it is "Insufficient data" until the next holdings are uploaded.

**Except inside a period of several accounts (v1.16).** The day another account starts or closes cannot be left out. On that day, holdings older than a recorded flow are taken with the flow added to (or taken from) their value, and the return is labelled `estimated`. Not when the flow has no amount in rupees or takes out more than the holdings were worth. Period boundaries are not changed.

**Period boundaries.** Phase 1–2 snapshot mode needs a valuation at each boundary. A boundary is satisfied by a valuation within `boundary_tolerance_days` (7) before it; otherwise the result is null with label "Insufficient data". The same limit holds for benchmark values. 1M, 3M, 6M and the yearly periods start on the same day of the earlier month; from a month end they start on a month end. From Phase 2, `ib_valuation_daily` (holdings of the latest snapshot × daily prices) provides boundary values for priced holdings; unpriced holdings carry their entered value forward and the result is labelled `estimated`.

**XIRR (estimated).** Flows: −BV at start, −deposits / +withdrawals on their dates (or Δinvested at mid-point), +EV at end. Solved with `pyxirr.xirr` (Excel-compatible). No convergence → null, logged.

**Fees (gross → net, estimated).**
- Management/operation fee accrues daily: AUM × rate × days / 365.
- Performance fee: at each crystallisation date (default 31-Mar or exit), fee = rate × max(0, NAV − max(HWM, start NAV × (1 + hurdle × days/365))) when HWM = Y; without HWM the hurdle is measured from the period start.
- Net return = return computed on value minus accrued fees.

- Running fee and hurdle count day by day, each day under its own terms. When the performance fee rate changes, the fee is charged at the old rate up to the day before and a new count begins.
- Where a performance fee is charged (31-Mar, or a change of rate) the valuation of that day is used, or one up to 7 days older. Without one there is no net return.
- A product whose terms have catch-up with a performance fee gets no net return until CREST gives the catch-up formula. No fee terms: no net return either.
- The high-water mark starts at the value on the investment's start date. HWM, hurdle and fee are worked out per unit (value per unit = 1 at the start date), so money paid in or out does not count as profit or loss.

**Benchmarks.** TRI series; benchmark return = value(t₁)/value(t₀) − 1 for the same dates (nearest trading day on or before).

**Indian FY.** FYTD starts 1-Apr. If the first valuation is after the period start, the period starts there and is labelled "partial". This is for FYTD only: every other period without a valuation at its start is "Insufficient data" (§12.4).

### 12.4 Edge cases

| Case | Result |
|---|---|
| No valuation before period start | null, "Insufficient data" (FYTD: "partial", §12.3) |
| One sub-period of a longer period is null | The whole period is null, "Insufficient data": leaving the part out could give a wrong figure |
| BV ≤ 0 (all positions new, or payables exceed assets) | null for that sub-period; the next sub-period starts from its BV; logged to Sentry if BV < 0 |
| Large flow (|CF| > 50% of BV) in a sub-period | Result shown with caution icon "large flow — estimate less reliable" |
| Denominator BV + Σ wᵢCFᵢ ≤ 0 | null for that sub-period |
| Account closed mid-period | Included until its closing snapshot (EV = 0 with withdrawal flow = final value). Periods that end later keep the return up to that day. EV = 0 with recorded flows but net withdrawals below half of BV → null: the payment out is missing |
| Non-advised lines | Excluded from advised returns; their own returns visible on the account page |
| Reported figures | Never used in calculations; shown separately as "Reported" |

### 12.5 Implementation

- `app/analytics/valuation.py`, `returns.py`, `fees.py`, `periods.py`, `aggregate.py`: pure functions taking plain dataclasses, returning `Decimal`s; no database access.
- Internal maths in `Decimal` (28-digit context); stored as NUMERIC; percentages stored as fractions (0.1234 = 12.34%).
- `ib_performance_cache` key: (entity_type, entity_id, period_code, as_of_date, method, basis). Invalidated for affected entities on commit, edit, price load or fee change; recomputed by the worker.

### 12.6 Returns across accounts, holdings, products and the firm

**Fees.** PMS and offshore fund values are already after the manager's fees, which are never taken off again; AIF and mutual fund values are treated the same way. The return before fees is therefore after the manager's fees, and the return after fees also takes off CREST's fee: the CREST terms of the account's investment where it has any, else the client's `crest_client` terms. A client's return after fees shows only when every account has terms. CREST's fee may be entered for a client on the performance page (Analyst+).

**Adding up.** For each sub-period the gain and the base of every part (account, or holding) are added, then the sub-periods are chain-linked. A part counts only when it has a value at both ends, so a new one is new money at its first value and not a profit. If one part that counts has no result, the whole period has none. The period ends where the open account with the oldest values ends. In an account with both advised and other holdings, money put in and taken out is estimated from the advised invested amount, not from the recorded flows.

**Holdings and asset classes.** A holding is one instrument across the client's advised accounts. Money in and out is estimated from the change in its invested amount, so dividends and interest are not part of these returns, and there is no return after fees. Cash and payables are left out.

**Products and the firm.** An account belongs to the product in its Product field, else to its only running investment, and counts once. A product takes the whole of each of its accounts. The firm takes the advised holdings. Client and product returns are worked out when the page is read; the firm's are stored in `ib_performance_cache` by the worker job `performance_totals`.

**Top movers.** The holdings whose price change over the last month moved advised assets most, up and down.

**Benchmark.** The one chosen on the client or product, else Nifty 500 TRI.

**XIRR.** Estimated, before CREST's fee, shown per period beside the other returns: per year when the period is over 365 days, otherwise for the period itself, like them. A part that appears is money paid in at its first value.

**Exchange rates.** The rupee cost of a foreign line is its cost at the rate of each upload. The change in it that comes from the rate alone, over what was held in both uploads, is not money put in or taken out. Money sold leaves at the earlier rate.

**Foreign holdings.** The holding also shows its return in its own currency, from the values and cost as uploaded, with no benchmark.

**Product NAVs.** Entered in the portal (Analyst+); a date entered again is corrected. They are shown as history and do not yet change the value of any holding (§12.1).

---

## 13. Market Data (Phase 2)

| # | Data | Source | Format | Frequency / time | Stored in |
|---|---|---|---|---|---|
| 1 | NSE equity, ETF, REIT, InvIT closes | NSE CM bhavcopy (UDiFF) | CSV in ZIP | Trading days, 19:30 IST | ib_prices |
| 2 | BSE closes (BSE-only scrips) | BSE equity bhavcopy | CSV | Trading days, 19:30 IST | ib_prices |
| 3 | Mutual fund NAVs | AMFI `NAVAll.txt` | Text (`;` separated, with ISINs) | Daily, 23:00 IST (NAVs published late evening), and again at 07:00 | ib_prices |
| 4 | USD/INR (and other used currencies) | FBIL reference rate | Web/CSV | Business days, ~13:30 IST; loaded from files for now (M12) | ib_fx_rates |
| 5 | Benchmarks | Nifty Indices (Nifty 50 TRI, Nifty 500 TRI, Nifty Midcap 150 TRI, Nifty Smallcap 250 TRI), BSE (BSE 500 TRI), gold (domestic gold price in INR), S&P 500 Total Return (USD) | CSV / vendor | Trading days | ib_benchmark_values |
| 6 | US stock closes | Vendor API to be chosen (§31 item 3) | JSON | US trading days, 07:00 IST next day | ib_prices |
| 7 | Offshore fund / PMS NAVs | Product statements via template or portal | — | Monthly | ib_product_navs |
| 8 | Security masters | NSE equity list, BSE scrip master, AMFI scheme master | CSV | Weekly (Sunday) | ib_instruments |

Rules:
- Trading calendar from NSE holiday list (loaded yearly into `ib_market_holidays`).
- Each run writes `ib_market_data_runs` (source, for_date, started_at, finished_at, status, rows_loaded, error). Re-running a source for a date is idempotent (upsert on instrument + date + source).
- Source priority per instrument: NSE > BSE for listed stocks; AMFI for MFs; vendor for US.
- Failure → retry schedule, then email to Admins and red status in Admin → Market data. Valuations fall back to the last price with a stale flag.
- Data is used only internally; vendor licence terms checked before Phase 2 (§31 item 3).

---

## 14. User Journeys

### Journey 1 — Monthly portfolio update (most common)

1. Analyst logs in → Clients → selects the client.
2. Client Overview → **Download template** → "Pre-filled: next update".
3. In Excel: fills As-of Date for each account updated, updates quantities and values from statements, deletes rows for sold positions (or sets Quantity = 0), adds new rows, updates PMS Summary and Cash Flows, updates action statuses.
4. Client Overview → **Upload template** → selects the file.
5. IntelBook stores and checks the file (structure, client, stale-file).
6. If stale: Analyst re-downloads and redoes the edits, or asks an Admin to override with a reason.
7. IntelBook normalises, routes, matches instruments, validates, builds the change set (typically < 30 s).
8. Review screen: summary bar, totals per account before → after, tabs, instrument decisions, warnings, errors.
9. If errors: **Download file with errors highlighted**, fix, upload again (new upload; the old one is discarded).
10. Analyst confirms instrument matches and acknowledges warnings.
11. **Commit** → one transaction, data_version + 1, returns recompute in background.
12. Client Overview refreshes with new values and as-of dates.

### Journey 2 — Onboarding a new client

1. Analyst → Clients → **New client**: name, type, RM; IntelBook assigns Client ID (or Analyst enters an existing one).
2. Downloads **Blank** template (Client sheet pre-filled).
3. Fills Holders, Accounts and holdings — several As-of Dates per account may be included to back-fill history (oldest first is not required).
4. Uploads, reviews (all rows Added), commits.
5. For the reference client: totals per account and sleeve are checked against the existing workbook's Dashboard (§26.6).

### Journey 3 — In-portal quick edit

1. Analyst opens Account page → holding line → edit icon on a field (e.g. Avg Cost).
2. Enters the new value and a mandatory reason ("Cost updated after broker confirmation").
3. Save → new snapshot version with the change, audit row with before/after and reason, data_version + 1, recompute queued.

### Journey 4 — Admin adds a user

1. Admin → Admin → Users → **Invite user** (name, email, role).
2. Invitee receives the email, opens the link, sets a password (and enrols MFA if Admin).
3. User logs in and works according to the role. Admin can change the role or deactivate at any time (effective within 30 s).

### Journey 5 — Generate and send a client report

1. Analyst or Viewer → Client Overview → **Generate report**.
2. Picks report date (default: latest as-of date), sections, format (PDF, Excel or both).
3. IntelBook renders in the background (< 20 s), stores in `ib-reports`, archives the record.
4. User downloads via a 60-minute link and shares with the client outside IntelBook.

### Journey 6 — Resolve an unverified instrument

1. Admin → Instrument master → Unverified queue: "RIIT" (created from an upload, no ISIN).
2. Admin searches the master, finds the confirmed record with the correct ISIN.
3. **Merge** RIIT into it: all holding lines repointed; "RIIT" saved as an alias; audit row.
4. Or, if it is genuinely new: fill ISIN, asset class, sector and **Verify**.

### Journey 7 — Restore a previous snapshot version

1. Analyst notices a wrong commit on an account (Account page → Snapshot timeline → version picker).
2. Admin opens the version list, compares versions (diff), clicks **Restore version n** with a reason.
3. A new version (n+2) is created as a copy of version n; nothing is deleted; audited `SNAPSHOT_RESTORE`.

### Journey 8 — Record a fee change for a client

1. Analyst → Account page → Fee terms → **Change terms** (or Products & Fees sheet).
2. Enters new rates and Effective From; previous row is closed the day before; audit row; returns (net) recomputed from that date.

---

## 15. Screen Requirements

Conventions on all screens: Indian number format (1,00,00,000) with a ₹ / ₹ L / ₹ Cr toggle (default ₹ Cr on dashboards, ₹ on detail grids); dates `DD-MMM-YYYY`; every number links to its source; as-of date shown next to every value; non-advised amounts in grey italics labelled "memo"; role-restricted controls are not rendered at all.

| # | Screen | Route | Access | Key content and actions |
|---|---|---|---|---|
| 1 | Login | `/login` | Public | Email + password, MFA step. No sign-up or forgot-password link. Session-expired message. |
| 2 | Invite / reset | `/invite/[token]`, `/reset/[token]` | Token holder | Set password, MFA enrolment for Admins |
| 3 | Firm Home | `/dashboard` (`/` redirects here) | All | Advised AUM, number of active clients, AUM by asset class and by product, stale-data alerts (accounts not updated > `stale_account_days` = 35 days), uploads awaiting review, action items due in 14 days, unverified instruments count (Admin). Phase 2: value-over-time chart, top movers. |
| 4 | Clients list | `/clients` | All | Search by name / Client ID; columns: Client ID, name, RM, advised AUM, return FYTD (Phase 2), last updated, data-health dot (green: all accounts ≤ 35 days and no open errors; amber: some stale; red: unverified instruments or failed tie-out). **New client** (Admin/Analyst). |
| 5 | Client Overview | `/clients/[id]` | All | KPI tiles: advised net worth, invested, P&L, return on cost, XIRR (Phase 2); breakdown by sleeve, holder and asset class; account directory with type, provider, as-of date, advised status; non-advised memo block; returns table vs benchmark (Phase 2); value-over-time chart (Phase 2); allocation donut; plan vs actual (Phase 3); open action items; data requests; report archive. Buttons: **Download template** (3 options), **Upload template**, **Generate report**. |
| 6 | Account page | `/clients/[id]/accounts/[accountId]` | All | Holdings grid (sortable, filterable by asset class, column chooser, export CSV for Admin/Analyst); snapshot timeline with version picker; diff between two dates or versions; uploads that changed it; PMS summary and tie-out status; cash flows; fee terms with history; product link; in-portal edit icons (Admin/Analyst). |
| 7 | Holder page | `/clients/[id]/holders/[holderId]` | All | Holder details (PAN masked; Admin reveal button), accounts, totals |
| 8 | Consolidated holdings | `/clients/[id]/consolidated` | All | Same instrument across accounts and holders; overlap list; concentration (top 10, single-stock %, single-AMC %, sector, fund house) with warnings above the limits |
| 9 | Client advisory | `/clients/[id]/advisory` | All (reconciliation tab Admin/Analyst) | Tabs: Views, Review notes, Action plan (list; board from Phase 3), Allocation plans (versions; plan vs actual Phase 3), Data requests, Reconciliation notes |
| 10 | Client performance | `/clients/[id]/performance` | All (Phase 2) | Returns by period and level, gross/net toggle, benchmark comparison, method and data-quality labels |
| 11 | Client uploads | `/clients/[id]/uploads` | Admin/Analyst | Uploads of this client |
| 12 | Instruments | `/instruments`, `/instruments/[id]` | All | Search; master data; aliases; price chart (Phase 2); firm view and client views; which clients hold it and how much |
| 13 | Products | `/products`, `/products/[id]` | All | Product list; product page: total AUM, investing clients with amount / return / fee terms, NAV history, aggregate return (Phase 2) |
| 14 | Uploads | `/uploads` | Admin/Analyst | All uploads (who, when, client, status, counts); click → review screen or committed diff |
| 15 | Review screen | `/uploads/[uploadId]/review` | Admin/Analyst | §10.3 |
| 16 | Advisory (firm) | `/advisory` | All | Firm views board (Phase 3), action items across clients by status, open data requests across clients, concentration across clients and clients above a limit |
| 17 | Reports | `/reports` | All | Generate (client, date, sections, format); archive across clients with filters |
| 18 | Admin | `/admin/users`, `/admin/products`, `/admin/instruments`, `/admin/templates`, `/admin/settings`, `/admin/audit-log`, `/admin/restore`, `/admin/market-data` | Admin (market-data read-only for Analyst) | M11 |
| 19 | Profile | `/profile` | All | Name, change password, MFA enrol/disable (not for Admins), active sessions with "sign out everywhere" |

Empty, loading and error states are designed for every screen (skeleton loaders; "No data yet — download a blank template to start").

---

## 16. Permissions and Access Control

All checks are enforced server-side on every request. The UI hides controls by role but the backend never trusts the UI or the JWT role claim.

| Resource / action | Admin | Analyst | Viewer |
|---|---|---|---|
| Log in, view own profile, change own password | Yes | Yes | Yes |
| View all client data (holdings, values, returns) | Yes | Yes | Yes |
| View advisory content (views, notes, actions, plans, data requests) | Yes | Yes | Yes |
| View reconciliation notes | Yes | Yes | No |
| View full external refs (account numbers) | Yes | Yes | Masked |
| Download template | Yes | Yes | No |
| Upload template, resolve matches, acknowledge warnings, commit/discard | Yes | Yes | No |
| Override stale-file check | Yes | No | No |
| In-portal edit (holdings, master data, advisory) | Yes | Yes | No |
| Create client / holder / account | Yes | Yes | No |
| Soft delete holding line, advisory item | Yes | Yes | No |
| Soft delete client / holder / account | Yes | No | No |
| Restore soft-deleted items or old snapshot versions | Yes | No | No |
| Write advisory content (client views, notes, actions, plans, data requests, reconciliation notes) | Yes | Yes | No |
| Write firm views | Yes | Yes | No |
| Set client fee terms, client investments | Yes | Yes | No |
| Manage products and default fees | Yes | No | No |
| Create instrument during review (unverified) | Yes | Yes | No |
| Verify / edit / merge instruments, manage aliases | Yes | No | No |
| Generate and download reports | Yes | Yes | Yes |
| Manage users and roles, MFA reset, session revoke | Yes | No | No |
| Manage template versions | Yes | No | No |
| Manage settings | Yes | No | No |
| View audit log | Yes | No | No |
| Reveal full PAN | Yes | No | No |
| View market-data status | Yes | Yes | No |
| Re-run market-data job | Yes | No | No |

**Implementation.**
- Backend: `get_current_user()` dependency in `app/api/deps.py`; `require_role(Role.ANALYST)` (Analyst or Admin) and `require_role(Role.ADMIN)` dependencies on every route; a startup check fails if any route has no role dependency (default deny).
- Viewer-masked fields are masked in the response serializer, not in the UI.
- Frontend: `usePermissions()` hook with `can('commit_upload')` etc. and a `<RoleGuard roles={[...]}>` component; Admin-only elements are not rendered for others.
- Per-client restriction (when enabled): `ib_user_client_access` filters every client-scoped query in the repository layer.

---

## 17. API Requirements

### 17.1 Conventions

- Base path: `/api/v1/intelbook` (FastAPI `APIRouter`, defined in `app/router.py`). Paths below are relative to it.
- JSON, `snake_case` fields. Dates `YYYY-MM-DD`, timestamps ISO-8601 UTC. Money as strings with 4 decimals (no floats on the wire).
- Envelope:

```
Success: {"isSuccess": true,  "message": "OK", "data": {...}, "meta": {"page": 1, "page_size": 50, "total": 230}}
Failure: {"isSuccess": false, "message": "Readable summary", "data": null,
          "errors": [{"code": "E-206", "field": "account_code", "detail": "..."}]}
```

- HTTP status is always meaningful: 200/201 success; 400 validation; 401 unauthenticated; 403 forbidden; 404 not found; 409 conflict (state or version); 413 too large; 422 schema; 423 locked; 429 rate-limited; 503 dependency down. `isSuccess` mirrors it (false for every non-2xx).
- Pagination `?page=&page_size=` (max 200); sorting `?sort=field,-field`; filters as query parameters.
- Every response carries `X-Request-ID`. Write endpoints that change client data accept `If-Match: <data_version>` (optional for portal edits; mismatch → 409).
- OpenAPI schema published at `/api/v1/intelbook/openapi.json` (behind login in staging/prod); the TypeScript client is generated from it (`orval`).

### 17.2 Endpoints

**Auth**

| Method | Path | Purpose | Access |
|---|---|---|---|
| POST | `/auth/token` | Email + password → tokens, or `mfa_required` ticket | Public (rate-limited) |
| POST | `/auth/mfa/verify` | Ticket + TOTP or recovery code → tokens | Public (ticket) |
| POST | `/auth/refresh` | Rotate refresh cookie, new access token | Cookie |
| POST | `/auth/logout` | Revoke current session | Authenticated |
| GET | `/auth/me` | Current user, role, permissions list | Authenticated |
| POST | `/auth/invite/accept` | Token + new password | Token |
| POST | `/auth/password/reset` | Token + new password | Token |
| POST | `/auth/password/change` | Old + new password | Authenticated |
| POST | `/auth/mfa/enroll`, `/auth/mfa/confirm` | Start / confirm TOTP enrolment | Authenticated |
| GET / DELETE | `/auth/sessions`, `/auth/sessions/{id}` | List / revoke own sessions | Authenticated |

**Clients, holders, accounts**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/clients` | List (search, status, RM, health) | All |
| POST | `/clients` | Create | Analyst+ |
| GET | `/clients/{id}` | Overview with KPIs | All |
| PUT | `/clients/{id}` | Update | Analyst+ |
| DELETE | `/clients/{id}` | Soft delete (reason) | Admin |
| GET / POST | `/clients/{id}/holders` | List / create holder | All / Analyst+ |
| GET / PUT / DELETE | `/holders/{id}` | Get / update / soft delete | All / Analyst+ / Admin |
| POST | `/holders/{id}/pan/reveal` | Return full PAN (audited) | Admin |
| GET / POST | `/clients/{id}/accounts` | List / create account | All / Analyst+ |
| GET / PUT / DELETE | `/accounts/{id}` | Get / update / soft delete | All / Analyst+ / Admin |

**Template and uploads**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/clients/{id}/template?mode=blank\|current\|next` | Stream the generated `.xlsx` | Analyst+ |
| GET | `/template/blank` | Blank template without a client | Analyst+ |
| GET / POST | `/template/versions` | List / add spec version | Admin |
| PUT | `/template/versions/{id}` | Mark current / accepted | Admin |
| POST | `/uploads` | Multipart upload → `upload_id` (202) | Analyst+ |
| GET | `/uploads` | List (client, status, user, date) | Analyst+ |
| GET | `/uploads/{id}` | Status and counts (polled) | Analyst+ |
| GET | `/uploads/{id}/review` | Change set, totals, errors, warnings, decisions (paged per sheet) | Analyst+ |
| POST | `/uploads/{id}/issues/{issue_id}/acknowledge` | Acknowledge a warning | Analyst+ |
| POST | `/uploads/{id}/issues/acknowledge` | Bulk acknowledge by code | Analyst+ |
| POST | `/uploads/{id}/matches/{row_ref}` | Instrument decision (pick / create) | Analyst+ |
| POST | `/uploads/{id}/missing/{change_id}` | Tick/untick "mark inactive / archive" | Analyst+ |
| POST | `/uploads/{id}/stale-override` | Override with reason | Admin |
| POST | `/uploads/{id}/reprocess` | Re-run checks on the same file | Analyst+ |
| POST | `/uploads/{id}/commit` | Commit (409 on conflict) | Analyst+ |
| POST | `/uploads/{id}/discard` | Discard with optional reason | Analyst+ |
| GET | `/uploads/{id}/error-file` | Workbook with errors highlighted | Analyst+ |
| GET | `/uploads/{id}/original` | Original file (60-min link) | Analyst+ |

**Holdings**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/accounts/{id}/snapshots` | Timeline (dates, versions, sources) | All |
| GET | `/snapshots/{id}` | Snapshot with lines | All |
| GET | `/snapshots/diff?from={id}&to={id}` | Diff between two snapshots/versions | All |
| PATCH | `/holding-lines/{id}` | Edit fields + reason → new version | Analyst+ |
| POST | `/accounts/{id}/holding-lines` | Add a line + reason → new version | Analyst+ |
| DELETE | `/holding-lines/{id}` | Remove line + reason → new version | Analyst+ |
| POST | `/snapshots/{id}/restore` | Restore old version (reason) | Admin |
| GET / POST | `/accounts/{id}/cash-flows` | List / add | All / Analyst+ |
| PUT / DELETE | `/cash-flows/{id}` | Edit / soft delete | Analyst+ |
| GET / POST | `/accounts/{id}/pms-summaries` | List / add | All / Analyst+ |

**Instruments**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/instruments?q=&status=&asset_class=` | Search (status=unverified for the queue) | All |
| GET | `/instruments/{id}` | Detail, aliases, holders | All |
| POST | `/instruments` | Create | Admin |
| PUT | `/instruments/{id}` | Update / verify | Admin |
| POST | `/instruments/{id}/merge` | Merge into `target_id` | Admin |
| GET / POST / DELETE | `/instruments/{id}/aliases` | Manage aliases | All / Admin / Admin |
| GET | `/instruments/{id}/prices` | Price history (Phase 2) | All |

**Advisory**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET / POST | `/views/firm` | List / create firm view | All / Analyst+ |
| PUT / DELETE | `/views/firm/{id}` | Supersede / soft delete | Analyst+ |
| GET / POST / PUT / DELETE | `/clients/{id}/client-views[/{view_id}]` | Client views | All / Analyst+ |
| GET | `/clients/{id}/views` | The view in force on every holding: client view, else firm view | All |
| GET | `/firm/action-items`, `/firm/data-requests` | Actions and data requests of all clients | All |
| GET | `/clients/{id}/{review-notes,action-items,data-requests,allocation-plans}/{item_id}/history` | Status history (reasons for Analyst+ only) | All |
| GET / POST / PUT / DELETE | `/clients/{id}/review-notes[/{note_id}]` | Review notes | All / Analyst+ |
| GET / POST / PUT / DELETE | `/clients/{id}/action-items[/{item_id}]` | Action items | All / Analyst+ |
| GET / POST / PUT / DELETE | `/clients/{id}/allocation-plans[/{plan_id}]` | Plans with lines | All / Analyst+ |
| GET | `/clients/{id}/allocation-plans/{plan_id}/vs-actual` | Plan vs actual (Phase 3) | All |
| GET | `/clients/{id}/plans-vs-actual?date=` | Every active plan vs actual | All |
| GET / POST / PUT / DELETE | `/clients/{id}/data-requests[/{req_id}]` | Data requests | All / Analyst+ |
| GET / POST / PUT / DELETE | `/clients/{id}/reconciliation-notes[/{note_id}]` | Internal notes | Analyst+ |

**Products and fees**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET / POST | `/products` | List / create | All / Admin |
| GET / PUT / DELETE | `/products/{id}` | Get / update / soft delete | All / Admin / Admin |
| GET / POST | `/products/{id}/fee-schedules` | Default fees | All / Admin |
| GET / POST | `/products/{id}/navs` | NAV history | All / Analyst+ |
| GET / POST | `/accounts/{id}/investments` | Client investments | All / Analyst+ |
| PUT | `/investments/{id}` | Update | Analyst+ |
| GET / POST | `/accounts/{id}/fee-schedules` | Client fee terms (new effective-dated row) | All / Analyst+ |
| GET | `/clients/{id}/fees/effective?date=` | Resolved fee terms per account | All |

**Analytics**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET | `/clients/{id}/valuation?date=` | Totals by account, holder, sleeve, asset class; advised vs memo | All |
| GET | `/clients/{id}/consolidated?date=` | Consolidated holdings, overlap, concentration | All |
| GET | `/clients/{id}/performance?level=&periods=&basis=` | Returns (Phase 2) | All |
| GET | `/products/{id}/performance` | Product aggregate (Phase 2) | All |
| GET | `/firm/concentration` | Concentration across clients, and clients above a limit | All |
| GET | `/instruments/{id}/holders` | Which clients hold an instrument, and how much | All |
| GET | `/firm/dashboard` | Firm KPIs, alerts (basic in Phase 1, full in Phase 2) | All |

**Reports**

| Method | Path | Purpose | Access |
|---|---|---|---|
| POST | `/clients/{id}/reports` | Generate (date, sections, format) → job id (202) | All roles |
| GET | `/clients/{id}/reports` | Archive for client | All |
| GET | `/reports` | Archive across clients | All |
| GET | `/reports/{id}` | Status | All |
| GET | `/reports/{id}/download` | 60-minute link (audited `REPORT_DOWNLOADED`) | All |

**Admin**

| Method | Path | Purpose | Access |
|---|---|---|---|
| GET / POST | `/admin/users` | List / invite | Admin |
| PUT | `/admin/users/{id}` | Role, name, active | Admin |
| POST | `/admin/users/{id}/resend-invite`, `/reset-link`, `/mfa-reset`, `/revoke-sessions` | User actions | Admin |
| POST | `/admin/users/{id}/delete` | Permanent delete; body `{confirmEmail}`; rules in §5.1 | Admin |
| GET | `/admin/audit-log` | Search | Admin |
| GET | `/admin/audit-log/export` | CSV export (audited) | Admin |
| GET | `/admin/deleted?entity_type=` | Soft-deleted records | Admin |
| POST | `/admin/restore` | Restore `{entity_type, id, reason}` | Admin |
| GET / PUT | `/admin/settings` | Read / update settings | Admin |
| GET | `/admin/market-data/runs` | Run history and stale instruments | Admin, Analyst |
| POST | `/admin/market-data/runs` | Re-run `{source, date}` | Admin |
| GET | `/health`, `/health/ready` | Liveness / readiness (DB, Blob) | Public (no details) |

---

## 18. Database and Data Model

### 18.1 Conventions

- PostgreSQL on Supabase in Stage 1 and Azure Flexible Server (PostgreSQL 16) in Stage 2; the same major version is used locally and on both platforms where possible, and nothing depends on version-specific features. One database, schema `public`, every table prefixed `ib_`. **Alembic owns the schema**; no DDL outside migrations.
- Two database roles: `ib_owner` (owns tables, used only by migrations) and `ib_app` (used by API and worker; `SELECT/INSERT/UPDATE` on business tables, **no `DELETE`** except on the two calculated tables `ib_valuation_daily` and `ib_performance_cache` (permanent user delete goes through the `ib_delete_user()` function, §22.5), only `INSERT/SELECT` on `ib_audit_log`).
- Types: ids `UUID DEFAULT gen_random_uuid()`; money `NUMERIC(20,4)`; quantity `NUMERIC(24,8)`; price/NAV `NUMERIC(20,8)`; FX `NUMERIC(12,6)`; percentages and rates `NUMERIC(9,6)` stored as fractions; timestamps `TIMESTAMPTZ`. **No floats.**
- Enumerations as `TEXT` with `CHECK` constraints (values in §9.4 and below), lowercase.
- **Standard columns** on every mutable business table (written `[std]` below): `created_at TIMESTAMPTZ NOT NULL DEFAULT now()`, `created_by UUID`, `updated_at TIMESTAMPTZ`, `updated_by UUID`, `is_deleted BOOLEAN NOT NULL DEFAULT false`, `deleted_at TIMESTAMPTZ`, `deleted_by UUID`, `deleted_reason TEXT`. All `*_by` columns reference `ib_users(id)`.
- Every query of business data filters `is_deleted = false` through the repository layer (and partial indexes).

### 18.2 Entity overview

```
ib_users ─< ib_sessions        ib_users ─< ib_user_client_access >─ ib_clients
ib_audit_log (append-only)     ib_settings     ib_template_versions

ib_clients ─< ib_holders ─< ib_accounts ─< ib_snapshots ─< ib_holding_lines >─ ib_instruments ─< ib_instrument_aliases
    │                          │  │                                               └─< ib_prices
    │                          │  ├─< ib_client_investments >─ ib_products ─< ib_product_navs
    │                          │  ├─< ib_pms_statement_summaries               └─< ib_fee_schedules (product_default)
    │                          │  └─< ib_cash_flows        ib_fee_schedules (client_investment / crest_client)
    ├─< ib_allocation_plans ─< ib_allocation_plan_lines
    ├─< ib_client_views, ib_review_notes, ib_action_items, ib_data_requests, ib_reconciliation_notes
    ├─< ib_uploads ─< ib_upload_batches, ib_upload_changes, ib_upload_issues
    └─< ib_reports
ib_firm_views   ib_fx_rates   ib_benchmarks ─< ib_benchmark_values   ib_market_data_runs   ib_market_holidays
ib_jobs (work queue)   ib_valuation_daily, ib_performance_cache (derived)
Phase 4: ib_transactions, ib_corporate_actions, ib_tax_lots
```

### 18.3 Access, audit and system tables

```
ib_users
  id UUID PK
  email CITEXT UNIQUE NOT NULL
  full_name TEXT NOT NULL
  role TEXT NOT NULL CHECK (role IN ('admin','analyst','viewer'))
  is_active BOOLEAN NOT NULL DEFAULT true
  password_hash TEXT                         -- bcrypt; null until invite accepted
  password_changed_at TIMESTAMPTZ
  invite_token_hash TEXT, invite_expires_at TIMESTAMPTZ
  reset_token_hash TEXT,  reset_expires_at TIMESTAMPTZ
  mfa_enabled BOOLEAN NOT NULL DEFAULT false
  mfa_secret_encrypted BYTEA                 -- AES-256-GCM, key IB_FIELD_ENCRYPTION_KEY
  mfa_recovery_hashes TEXT[]
  failed_login_count INT NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ
  last_login_at TIMESTAMPTZ
  invited_by UUID FK ib_users, invited_at TIMESTAMPTZ
  created_at, updated_at

ib_sessions
  id UUID PK, user_id UUID FK NOT NULL
  refresh_token_hash TEXT NOT NULL, previous_token_hash TEXT
  created_at, last_seen_at, expires_at TIMESTAMPTZ NOT NULL
  revoked_at TIMESTAMPTZ, revoke_reason TEXT
  ip_address INET, user_agent TEXT

ib_user_client_access   user_id FK, client_id FK, PK (user_id, client_id), created_at, created_by

ib_audit_log            -- append-only
  id BIGSERIAL PK
  event_time TIMESTAMPTZ NOT NULL DEFAULT now()
  user_id UUID                                -- null for system jobs
  event_type TEXT NOT NULL                    -- §23.2
  entity_type TEXT NOT NULL                   -- table name without prefix
  entity_id UUID
  client_id UUID                              -- for fast per-client search
  batch_id UUID                               -- upload id for commits
  before_state JSONB, after_state JSONB
  reason TEXT
  ip_address INET, user_agent TEXT, request_id TEXT, session_id UUID
  prev_hash BYTEA, row_hash BYTEA NOT NULL    -- SHA-256 hash chain (tamper evidence)

ib_settings             key TEXT PK, value JSONB NOT NULL, description TEXT, updated_by, updated_at
ib_template_versions    id, version_code UNIQUE ('IB-T1.0'), sheet_definitions JSONB NOT NULL,
                        spec_checksum TEXT, is_current BOOLEAN, accepted_for_upload BOOLEAN,
                        activated_at, created_by, created_at
ib_jobs                 id, job_type, payload JSONB, status ('queued','running','done','failed'),
                        attempts INT, run_after TIMESTAMPTZ, locked_by TEXT, locked_at, last_error, created_at, finished_at
```

### 18.4 Client hierarchy

```
ib_clients
  id UUID PK
  client_code TEXT UNIQUE NOT NULL            -- 'CCL-000012'; CHECK ~ '^CCL-[0-9]{6}$'
  name TEXT NOT NULL
  client_type TEXT NOT NULL CHECK IN ('family','individual','corporate','trust')
  status TEXT NOT NULL CHECK IN ('prospect','active','paused','closed')
  onboarding_date DATE
  relationship_manager_id UUID FK ib_users
  risk_profile TEXT CHECK IN ('conservative','moderate','balanced','growth','aggressive')
  default_benchmark_id UUID FK ib_benchmarks
  data_version INTEGER NOT NULL DEFAULT 0
  notes TEXT, metadata JSONB
  [std]

ib_client_business_lines
  id UUID PK, client_id UUID FK NOT NULL
  business_line TEXT NOT NULL CHECK IN ('ria','pms','outer_pms')
  category TEXT CHECK: ria → IN ('individual','non_individual'); pms → IN ('individual','non_individual','nri');
                      outer_pms → NULL
  UNIQUE (client_id, business_line) WHERE is_deleted = false
  [std]

ib_holders
  id UUID PK, client_id UUID FK NOT NULL
  holder_code TEXT NOT NULL, UNIQUE (client_id, holder_code)
  name TEXT NOT NULL
  holder_type TEXT NOT NULL CHECK IN ('individual','huf','company','trust','llp','partnership')
  relation TEXT
  pan_encrypted BYTEA, pan_last_four CHAR(4), pan_hash BYTEA   -- hash (HMAC) allows duplicate-PAN detection
  date_of_birth DATE
  tax_status TEXT CHECK IN ('resident','nri','huf','company','trust','other')
  kyc_status TEXT, address JSONB, notes TEXT
  [std]

ib_accounts
  id UUID PK, client_id UUID FK NOT NULL, holder_id UUID FK NOT NULL
  account_code TEXT NOT NULL, UNIQUE (client_id, account_code)
  label TEXT
  account_type TEXT NOT NULL CHECK IN ('demat','pms','mf_platform','mf_folio','etf_demat','offshore_fund',
                                       'us_broker','aif','bank','nps','bond','fd','other')
  provider TEXT NOT NULL, external_ref TEXT, depository TEXT, dp_id TEXT
  currency CHAR(3) NOT NULL DEFAULT 'INR'
  is_advised BOOLEAN NOT NULL
  product_id UUID FK ib_products
  sleeve TEXT
  status TEXT NOT NULL CHECK IN ('active','closed')
  opened_on DATE, closed_on DATE, notes TEXT
  [std]
```

### 18.5 Holdings

```
ib_snapshots
  id UUID PK, account_id UUID FK NOT NULL
  as_of_date DATE NOT NULL
  version_num INTEGER NOT NULL
  status TEXT NOT NULL CHECK IN ('current','superseded','rolled_back')
  source TEXT NOT NULL CHECK IN ('template','portal','migration','statement')
  upload_id UUID FK ib_uploads
  supersedes_id UUID FK ib_snapshots
  edit_reason TEXT
  invested_inr NUMERIC(20,4), market_value_inr NUMERIC(20,4), line_count INTEGER
  committed_by UUID FK, committed_at TIMESTAMPTZ NOT NULL
  UNIQUE (account_id, as_of_date, version_num)
  UNIQUE (account_id, as_of_date) WHERE status = 'current'     -- partial unique index
  [std]

ib_holding_lines
  id UUID PK, snapshot_id UUID FK NOT NULL
  instrument_id UUID FK ib_instruments NOT NULL
  raw_name TEXT, raw_identifier TEXT, source_sheet TEXT, source_row INTEGER
  match_method TEXT CHECK IN ('isin','code','alias','fuzzy','manual','created')
  match_score NUMERIC(5,2)
  quantity NUMERIC(24,8) NOT NULL
  avg_cost NUMERIC(20,8)
  currency CHAR(3) NOT NULL
  fx_rate NUMERIC(12,6) NOT NULL DEFAULT 1
  invested_native NUMERIC(20,4), price_native NUMERIC(20,8), market_value_native NUMERIC(20,4) NOT NULL
  invested_inr NUMERIC(20,4), market_value_inr NUMERIC(20,4) NOT NULL
  unrealised_pnl_inr NUMERIC(20,4)           -- market_value_inr − invested_inr
  realised_pnl_reported NUMERIC(20,4), xirr_reported NUMERIC(9,6)
  is_advised BOOLEAN NOT NULL
  source_text TEXT, notes TEXT
  extra JSONB                                 -- folio, P/E, 1Y return, distribution TTM, maturity, rate, subscription date
  [std]

ib_pms_statement_summaries
  id, account_id FK, as_of_date DATE, product_id FK
  equity_cost, equity_value, cash_balance, payables, total_value NUMERIC(20,4)
  realised_gain_reported, income_reported NUMERIC(20,4), return_reported NUMERIC(9,6), return_period_text TEXT
  source_text TEXT, upload_id FK
  UNIQUE (account_id, as_of_date) WHERE is_deleted = false
  [std]

ib_cash_flows
  id, account_id FK, flow_date DATE NOT NULL
  flow_type TEXT CHECK IN ('deposit','withdrawal','fee','dividend','distribution','interest','tax')
  amount NUMERIC(20,4) NOT NULL CHECK (amount > 0), currency CHAR(3), fx_rate NUMERIC(12,6), amount_inr NUMERIC(20,4)
  is_external BOOLEAN NOT NULL               -- deposit/withdrawal = true
  source TEXT CHECK IN ('template','portal','transaction'), upload_id FK, notes TEXT
  [std]
```

### 18.6 Instruments, prices and benchmarks

```
ib_instruments
  id UUID PK
  isin CHAR(12)                               -- UNIQUE WHERE isin IS NOT NULL AND status <> 'merged'
  name TEXT NOT NULL, short_name TEXT
  asset_class TEXT NOT NULL CHECK IN ('equity','unlisted_equity','mutual_fund','etf','reit','invit','us_equity',
                                      'offshore_fund','aif','bond','fd','nps','cash','payable','structured','other')
  sub_class TEXT, nse_symbol TEXT, bse_code TEXT, amfi_code TEXT, ticker TEXT, exchange TEXT
  country CHAR(2) DEFAULT 'IN', currency CHAR(3) NOT NULL DEFAULT 'INR'
  sector TEXT, crest_sector TEXT, mf_category TEXT, fund_house TEXT, plan TEXT, option TEXT, expense_ratio NUMERIC(9,6)
  status TEXT NOT NULL CHECK IN ('active','unverified','delisted','merged')
  merged_into_id UUID FK ib_instruments
  verified_by UUID FK, verified_at TIMESTAMPTZ
  source TEXT CHECK IN ('nse','bse','amfi','vendor','manual','upload')
  metadata JSONB
  [std]

ib_instrument_aliases
  id, instrument_id FK NOT NULL, alias_normalised TEXT NOT NULL
  alias_type TEXT CHECK IN ('name','symbol','scheme_code','old_name','ticker')
  confirmed_by UUID FK, source_upload_id UUID FK
  UNIQUE (alias_normalised, alias_type) WHERE is_deleted = false
  [std]

ib_prices            instrument_id FK, price_date DATE, close NUMERIC(20,8), source TEXT, loaded_at
                     fell_from DATE      -- day of the price before, when this one is more than 20% below it
                     PK (instrument_id, price_date, source)
ib_fx_rates          rate_date DATE, base CHAR(3), quote CHAR(3) DEFAULT 'INR', rate NUMERIC(12,6), source TEXT
                     PK (rate_date, base, quote, source)
ib_benchmarks        id, name UNIQUE, is_tri BOOLEAN, currency CHAR(3), source TEXT, [std]
ib_benchmark_values  benchmark_id FK, value_date DATE, value NUMERIC(20,6), PK (benchmark_id, value_date)
ib_market_data_runs  id, source, for_date, started_at, finished_at, status, rows_loaded, error TEXT
ib_market_holidays   holiday_date DATE PK, exchange TEXT, description TEXT
```

### 18.7 Products and fees

```
ib_products
  id, name TEXT UNIQUE NOT NULL
  business_line TEXT NOT NULL CHECK IN ('ria','pms','outer_pms')
  product_type TEXT CHECK IN ('pms','offshore_fund','aif','mf','advisory','other')
  manager TEXT, mandate TEXT, currency CHAR(3), inception_date DATE
  benchmark_id UUID FK ib_benchmarks
  instrument_id UUID FK ib_instruments        -- for offshore fund classes priced by NAV
  status TEXT CHECK IN ('active','closed'), metadata JSONB
  [std]

ib_product_navs        id, product_id FK, nav_date DATE, nav NUMERIC(20,8), source TEXT, UNIQUE (product_id, nav_date), [std]

ib_client_investments
  id, account_id FK, product_id FK, start_date DATE NOT NULL, end_date DATE
  committed_amount, subscribed_amount NUMERIC(20,4), currency CHAR(3)
  status TEXT CHECK IN ('committed','active','redeemed'), notes TEXT
  UNIQUE (account_id, product_id, start_date) WHERE is_deleted = false
  [std]

ib_fee_schedules
  id
  scope TEXT NOT NULL CHECK IN ('product_default','client_investment','crest_client')
  scope_id UUID NOT NULL                     -- product id / client investment id / client id
  fee_party TEXT NOT NULL CHECK IN ('product_manager','crest')
  operation_fee_pct, management_fee_pct, performance_fee_pct, hurdle_pct NUMERIC(9,6)
  high_water_mark BOOLEAN, catch_up BOOLEAN
  crystallisation TEXT CHECK IN ('annual','on_exit')
  effective_from DATE NOT NULL, effective_to DATE
  approved_by UUID FK, notes TEXT
  EXCLUDE overlapping (scope, scope_id, fee_party, daterange(effective_from, effective_to)) WHERE is_deleted = false
  [std]
```

### 18.8 Advisory

```
ib_firm_views
  id, instrument_id FK NOT NULL
  view TEXT CHECK IN ('buy','accumulate','hold','reduce','sell','watch','avoid')
  conviction TEXT CHECK IN ('high','medium','low'), target_price NUMERIC(20,4)
  rationale TEXT, tags TEXT[], effective_from DATE NOT NULL, expires_on DATE
  superseded_by UUID FK ib_firm_views         -- one current row per instrument (UNIQUE WHERE superseded_by IS NULL AND NOT is_deleted)
  [std]
ib_client_views        id, client_id FK, instrument_id FK, view, rationale, effective_from, superseded_by, upload_id, [std]
ib_review_notes        id, client_id FK, theme TEXT NOT NULL, scope TEXT, observation TEXT, direction TEXT,
                       priority TEXT CHECK IN ('high','medium','low'), meeting_date DATE, next_review_date DATE,
                       status TEXT CHECK IN ('open','discussed','actioned','closed'), attachments JSONB, [std]
ib_action_items        id, client_id FK, review_note_id FK, title TEXT NOT NULL, detail TEXT,
                       owner_user_id FK, owner_text TEXT, timing TEXT, due_date DATE,
                       priority TEXT, status TEXT CHECK IN ('not_started','in_progress','done','dropped'),
                       completed_at TIMESTAMPTZ, [std]
ib_allocation_plans    id, client_id FK, plan_name TEXT NOT NULL, plan_date DATE NOT NULL, version_num INT,
                       status TEXT CHECK IN ('draft','active','superseded'), notes TEXT,
                       UNIQUE (client_id, plan_name, plan_date) WHERE is_deleted = false, [std]
ib_allocation_plan_lines
                       id, plan_id FK, product_id FK, asset_class TEXT,   -- exactly one of product_id / asset_class
                       holder_id FK, account_id FK, target_amount_inr NUMERIC(20,4), target_pct NUMERIC(9,6),
                       expected_return_pct NUMERIC(9,6), line_type TEXT, deployment_timeline TEXT, deploy_by_date DATE,
                       status TEXT CHECK IN ('planned','in_progress','deployed','dropped'), notes TEXT, [std]
ib_data_requests       id, client_id FK, item TEXT NOT NULL, requested_on DATE, due_date DATE,
                       status TEXT CHECK IN ('open','pending_client','received','closed'), resolved_on DATE, [std]
ib_reconciliation_notes
                       id, client_id FK, account_id FK, topic TEXT NOT NULL, related_sheet TEXT,
                       discrepancy_type TEXT, note TEXT NOT NULL, resolution TEXT, resolved_at TIMESTAMPTZ, [std]
```

### 18.9 Uploads, reports and derived data

```
ib_uploads
  id UUID PK, client_id FK (null until identified)
  uploaded_by FK NOT NULL, uploaded_at TIMESTAMPTZ NOT NULL
  original_filename TEXT, storage_path TEXT NOT NULL, file_size BIGINT, file_hash CHAR(64) NOT NULL
  template_version TEXT, file_data_version INT, processed_against_version INT
  status TEXT CHECK IN ('uploaded','processing','review_required','committing','committed','discarded','failed')
  stale_override_by FK, stale_override_reason TEXT
  row_count, added_count, updated_count, removed_count, missing_count, error_count, warning_count INT
  processed_at, committed_at, discarded_at TIMESTAMPTZ, committed_by FK, discarded_by FK, discard_reason TEXT
  failure_detail TEXT

ib_upload_batches       -- one per (sheet, account, as_of_date) group; summary for the review screen
  id, upload_id FK, sheet_name TEXT, account_id FK, as_of_date DATE
  rows_parsed, rows_matched, rows_failed INT
  invested_before, invested_after, value_before, value_after NUMERIC(20,4)

ib_upload_changes       -- staged change set; nothing is written to business tables before commit
  id, upload_id FK, batch_id FK, sheet_name TEXT, row_number INT
  entity_type TEXT, natural_key TEXT, target_id UUID
  change_type TEXT CHECK IN ('added','updated','unchanged','removed','missing')
  old_values JSONB, new_values JSONB, changed_fields TEXT[]
  matched_instrument_id FK, match_method TEXT, match_score NUMERIC(5,2), candidates JSONB
  decision JSONB, decided_by FK, decided_at TIMESTAMPTZ
  apply_missing BOOLEAN DEFAULT false

ib_upload_issues
  id, upload_id FK, change_id FK, code TEXT, level TEXT CHECK IN ('error','warning','decision','info')
  sheet_name TEXT, row_number INT, column_name TEXT, message TEXT
  acknowledged_by FK, acknowledged_at TIMESTAMPTZ

ib_reports
  id, client_id FK, report_date DATE, sections JSONB, format TEXT CHECK IN ('pdf','xlsx')
  status TEXT CHECK IN ('queued','generating','ready','failed'), storage_path TEXT, file_hash CHAR(64)
  is_draft BOOLEAN, file_size INT, failure_detail TEXT      -- one row per file; never overwritten
  generated_by FK, generated_at TIMESTAMPTZ, [std]

ib_valuation_daily      account_id FK, val_date DATE, market_value_inr, invested_inr, net_flow_inr NUMERIC(20,4),
                        advised_value_inr, advised_invested_inr NUMERIC(20,4),      -- advised lines of advised accounts
                        priced_value_inr, entered_value_inr NUMERIC(20,4), stale_price_count INT,
                        PK (account_id, val_date)
ib_performance_cache    entity_type TEXT, entity_id UUID, period_code TEXT, as_of_date DATE, method TEXT,
                        basis TEXT CHECK IN ('gross','net'), value NUMERIC(12,8), benchmark_value NUMERIC(12,8),
                        data_quality TEXT CHECK IN ('exact','estimated','insufficient'), computed_at TIMESTAMPTZ,
                        start_date DATE, end_date DATE, partial BOOL, large_flow BOOL, guessed_flows BOOL,
                        PK (entity_type, entity_id, period_code, as_of_date, method, basis)
```

**Phase 4 (schema created in Phase 4 migration):** `ib_transactions` (account_id, instrument_id, trade_date, settle_date, txn_type, quantity, price, amount, currency, fx_rate, charges, taxes, source, upload_id, [std]), `ib_corporate_actions` (instrument_id, action_type split/bonus/merger/demerger/rights/dividend, ex_date, ratio, details), `ib_tax_lots` (account_id, instrument_id, open_txn_id, open_date, quantity_open, cost_inr, closed_by_txn_id).

### 18.10 Settings (seeded by data migration)

| Key | Default | Used by |
|---|---|---|
| qty_price_tolerance_pct | 1.0 | W-301 |
| pms_tieout_tolerance_pct | 0.5 | W-302 |
| pms_tieout_tolerance_abs_inr | 1000 | W-302 |
| value_move_warning_pct | 20 | W-303 |
| account_move_warning_pct | 30 | W-307 |
| fx_deviation_pct | 2.0 | W-313 |
| fuzzy_auto_threshold | 90 | §10.6 |
| fuzzy_candidate_threshold | 75 | §10.6 |
| max_snapshot_age_days | 370 | W-211 |
| stale_account_days | 35 | Firm Home, health dot |
| stale_price_days | 5 | Valuation |
| boundary_tolerance_days | 7 | Returns |
| single_stock_limit_pct / sector_limit_pct / fund_house_limit_pct | 0 (no limit) | Concentration warnings (M7) |
| upload_review_expiry_days | 14 | M4 |
| upload_max_mb / upload_max_rows | 25 / 20000 | E-002 |
| idle_timeout_minutes | 120 | M1 |
| client_access_restriction_enabled | false | §16 |

### 18.11 Key indexes

```
CREATE INDEX ON ib_holding_lines (snapshot_id);
CREATE INDEX ON ib_holding_lines (instrument_id);
CREATE INDEX ON ib_snapshots (account_id, as_of_date DESC) WHERE status = 'current';
CREATE UNIQUE INDEX ON ib_snapshots (account_id, as_of_date) WHERE status = 'current';
CREATE INDEX ON ib_accounts (client_id) WHERE is_deleted = false;
CREATE UNIQUE INDEX ON ib_instruments (isin) WHERE isin IS NOT NULL AND status <> 'merged';
CREATE INDEX ON ib_instruments USING gin (name gin_trgm_ops);       -- pg_trgm, candidate pre-filter
CREATE INDEX ON ib_instrument_aliases (alias_normalised);
CREATE INDEX ON ib_prices (instrument_id, price_date DESC);
CREATE INDEX ON ib_audit_log (entity_type, entity_id);
CREATE INDEX ON ib_audit_log (client_id, event_time DESC);
CREATE INDEX ON ib_audit_log (user_id, event_time DESC);
CREATE INDEX ON ib_upload_changes (upload_id, sheet_name, change_type);
CREATE INDEX ON ib_jobs (status, run_after);
```

Extensions allowed (standard PostgreSQL, available on both Supabase and Azure Flexible Server): `pgcrypto`, `pg_trgm`, `citext`, `btree_gist` (for the fee exclusion constraint).

---

## 19. Frontend Architecture

IntelBook's frontend is a standalone Next.js 15 App Router application in `intelbook/apps/web/`. It never connects to the database; every data call goes to the FastAPI backend.

### 19.1 Technology stack

| Concern | Choice | Version |
|---|---|---|
| Framework | Next.js App Router (`output: 'standalone'` for the container) | 15.x |
| Runtime | Node.js LTS | 20.x |
| Language | TypeScript (strict) | 5.x |
| Styling | Tailwind CSS | 3.x |
| Components | shadcn/ui + Radix UI | latest |
| Server state | TanStack Query | v5 |
| Client state | Zustand (auth and UI only) | v5 |
| HTTP | Axios with interceptors | 1.x |
| API types | Generated from OpenAPI with `orval` | latest |
| Tables / grids | TanStack Table (virtualised for > 500 rows) | v8 |
| Forms | react-hook-form + zod | latest |
| Charts | Recharts | 3.x |
| Icons | lucide-react | latest |
| Testing | Vitest + Testing Library; Playwright for E2E | latest |
| Errors | Sentry (Next.js SDK) | latest |

### 19.2 Folder structure

```
intelbook/apps/web/
├── src/
│   ├── app/
│   │   ├── (auth)/
│   │   │   ├── login/page.tsx
│   │   │   ├── invite/[token]/page.tsx
│   │   │   ├── reset/[token]/page.tsx
│   │   │   └── layout.tsx
│   │   ├── (intelbook)/                    # protected routes
│   │   │   ├── layout.tsx                  # shell: sidebar, top bar, error boundary
│   │   │   ├── dashboard/page.tsx          # Firm Home ("/" redirects here)
│   │   │   ├── clients/
│   │   │   │   ├── page.tsx                # client list
│   │   │   │   └── [id]/
│   │   │   │       ├── page.tsx            # client overview
│   │   │   │       ├── accounts/[accountId]/page.tsx
│   │   │   │       ├── holders/[holderId]/page.tsx
│   │   │   │       ├── consolidated/page.tsx
│   │   │   │       ├── performance/page.tsx
│   │   │   │       ├── advisory/page.tsx
│   │   │   │       ├── uploads/page.tsx
│   │   │   │       └── reports/page.tsx
│   │   │   ├── uploads/
│   │   │   │   ├── page.tsx
│   │   │   │   └── [uploadId]/review/page.tsx
│   │   │   ├── instruments/{page.tsx,[id]/page.tsx}
│   │   │   ├── products/{page.tsx,[id]/page.tsx}
│   │   │   ├── advisory/page.tsx
│   │   │   ├── reports/page.tsx
│   │   │   ├── profile/page.tsx
│   │   │   └── admin/
│   │   │       ├── users/ products/ instruments/ templates/
│   │   │       ├── settings/ audit-log/ restore/ market-data/
│   │   └── api/                            # route handlers: none hold secrets; same-origin proxy only if needed
│   ├── components/
│   │   ├── ui/                             # shadcn primitives
│   │   ├── layout/ (Sidebar, TopBar, PageShell)
│   │   ├── common/ (Money, DateText, SourceBadge, AsOfBadge, MethodLabel, RoleGuard, EmptyState)
│   │   ├── clients/ holdings/ upload/ instruments/ advisory/ products/ reports/ admin/ charts/
│   ├── services/api.ts                     # Axios instance + interceptors
│   ├── api/generated/                      # orval output (do not edit)
│   ├── hooks/ (useAuth, usePermissions, useClients, useSnapshots, useUpload, useIdleTimer)
│   ├── stores/ (authStore.ts, uiStore.ts)
│   ├── lib/ (auth.ts, jwt.ts, format.ts — Indian numbers, ₹ L / ₹ Cr, dates, utils.ts)
│   ├── types/
│   └── middleware.ts                       # route protection + security headers + CSP nonce
├── e2e/                                    # Playwright
├── next.config.ts, tailwind.config.ts, vercel.json, Dockerfile
```

### 19.3 API service layer (`src/services/api.ts`)

- Axios instance with `baseURL = NEXT_PUBLIC_API_BASE`, `withCredentials: true` (refresh cookie), `Authorization: Bearer <access token>` from `authStore`.
- Proactive refresh 30 s before expiry; one shared refresh promise so parallel requests wait for the same refresh.
- On 401 after a refresh attempt → clear store → redirect to `/login?reason=expired`.
- Unwraps the envelope; on `isSuccess: false` shows a toast with `message` (except for validation errors shown inline in forms).
- Sentry capture for 5xx and network errors (no request bodies, no PII).
- Every request sends `X-Request-ID` (UUID) so frontend and backend logs can be joined.

### 19.4 Auth flow (frontend)

1. `/login` form → `POST /auth/token`; if `mfa_required`, show the code step → `POST /auth/mfa/verify`.
2. Access token kept **in memory only** (Zustand, not persisted); refresh token is the HTTP-only cookie.
3. On page load, the app calls `POST /auth/refresh` to restore the session (cookie), then `GET /auth/me` for user, role and permission list.
4. `middleware.ts` redirects requests to `/(intelbook)/*` without the refresh cookie to `/login` (a convenience; the API is the real gate).
5. The role and permission list from `/auth/me` drive UI gating; Viewer write controls are not rendered.
6. `useIdleTimer` logs the user out after 2 hours without interaction (matches the server idle timeout) with a 60-second warning dialog.

### 19.5 State management rules

- Server data: TanStack Query only (`staleTime` 30 s for lists, 0 for upload status). Never copy server data into Zustand.
- UI state (sidebar, dialogs, toasts, ₹ unit toggle): `uiStore`.
- Auth state (user, role, access token, expiry): `authStore`.
- React Context only for non-reactive values (theme, locale).
- After commit or edit, invalidate the client's queries (`['client', id]` prefix).

### 19.6 Upload wizard

1. **Download** — choose blank / current / next update.
2. **Upload** — drag-and-drop or browse; client-side check of extension and size before POST.
3. **Processing** — poll `GET /uploads/{id}` every 3 s; stop after 3 consecutive failures and show an error state with retry; time-out message after 5 minutes.
4. **Review** — §10.3 (virtualised tables, sheet tabs, decisions, warnings, errors, missing items).
5. **Commit / Discard** — confirmation dialog repeating the client name, account count and value change.

### 19.7 Formatting and accessibility

- `format.ts`: Indian grouping via `Intl.NumberFormat('en-IN')`; ₹ L = /1e5, ₹ Cr = /1e7 with 2 decimals; negative numbers in brackets and red; dates `DD-MMM-YYYY`.
- WCAG 2.1 AA for upload, review, commit and client overview; keyboard navigation for the wizard and grids; colour is never the only signal (icons + text on health dots and warnings).

### 19.8 Security headers (middleware.ts)

- Content-Security-Policy with per-request nonce; `connect-src` limited to the API origin and Sentry.
- `X-Frame-Options: DENY`, `frame-ancestors 'none'`.
- `Strict-Transport-Security: max-age=31536000; includeSubDomains`.
- `Referrer-Policy: strict-origin-when-cross-origin`, `X-Content-Type-Options: nosniff`, `Permissions-Policy` (camera, microphone, geolocation off), `Cross-Origin-Opener-Policy: same-origin`.
- `Cross-Origin-Embedder-Policy` is **not** set in Phase 1 (it would block Sentry and font loading); revisit if needed.
- `<meta name="generator">` removed; no framework banners.

### 19.9 No AI attribution (UI)

No element of the frontend may mention AI, Claude or any AI tool: page titles, tooltips, labels, metadata, HTML comments, generator tags, source maps shipped to the browser, download file names.

---

## 20. Backend Architecture

The backend is a standalone FastAPI application at `intelbook/apps/api/` with its own `pyproject.toml`, Dockerfile and CI pipeline.

### 20.1 Libraries

| Library | Use |
|---|---|
| FastAPI + Uvicorn (Gunicorn workers in prod) | HTTP server and routing |
| Pydantic v2 + pydantic-settings | Request/response schemas (strict, `extra='forbid'`), configuration |
| SQLAlchemy 2.0 (async) + asyncpg | ORM and database access |
| Alembic | Migrations |
| openpyxl | Template generation and parsing; error-highlighted files |
| pandas | Aggregations and pivots in analytics and reports |
| rapidfuzz | Fuzzy instrument name matching |
| pyxirr | XIRR (Excel-compatible) |
| ReportLab (+ Pillow) | PDF reports |
| cryptography (AES-256-GCM) | Field encryption (PAN, MFA secrets) |
| bcrypt | Password hashing |
| pyotp | TOTP MFA |
| PyJWT | Access tokens |
| azure-storage-blob, azure-identity | FileStore on Azure Blob with managed identity |
| azure-communication-email | Invite and reset emails |
| httpx | Market-data sources |
| slowapi | Rate limiting |
| sentry-sdk, opentelemetry (Azure Monitor exporter) | Errors and traces |
| pytest, pytest-asyncio, hypothesis, testcontainers | Tests |
| ruff, mypy | Lint and types |

### 20.2 Folder structure

```
intelbook/
├── apps/
│   ├── api/
│   │   ├── main.py                     # app factory: lifespan, middleware, routers
│   │   ├── pyproject.toml
│   │   ├── Dockerfile
│   │   ├── alembic.ini
│   │   ├── alembic/versions/           # ib_* migrations (prefix ib_)
│   │   ├── app/
│   │   │   ├── router.py               # prefix /api/v1/intelbook
│   │   │   ├── api/
│   │   │   │   ├── deps.py             # get_db, get_current_user, require_role
│   │   │   │   └── endpoints/          # auth, clients, uploads, holdings, instruments, advisory,
│   │   │   │                           # products, analytics, reports, admin, health
│   │   │   ├── core/                   # config, security (jwt, passwords, mfa), crypto, rate limits, logging
│   │   │   ├── auth/verifier.py        # AuthVerifier interface + AppJWTVerifier
│   │   │   ├── storage/file_store.py   # FileStore interface + AzureBlobFileStore + LocalFileStore (dev/test)
│   │   │   ├── models/                 # SQLAlchemy models (ib_* tables)
│   │   │   ├── schemas/                # Pydantic schemas
│   │   │   ├── repositories/           # data access; soft-delete and client-access filters applied here
│   │   │   ├── services/
│   │   │   │   ├── template/           # spec loader, writer, reader
│   │   │   │   ├── imports/            # normalise, route, validate, change_set, commit  ← reused by statement readers
│   │   │   │   ├── instrument_matcher.py
│   │   │   │   ├── audit.py            # write_audit() with hash chain
│   │   │   │   ├── report_data.py, reports.py   # what a report holds; request, make, archive, download
│   │   │   │   ├── email.py
│   │   │   │   └── marketdata/         # PriceSource interface + nse, bse, amfi, fbil, benchmarks, us_vendor
│   │   │   ├── analytics/              # pure functions: valuation, returns, fees, periods, aggregate
│   │   │   ├── worker/                 # job runner (ib_jobs) + job handlers
│   │   │   └── reports/                # report content, PDF and Excel drawing, fonts
│   │   └── tests/ unit/ integration/ golden/ fixtures/ (anonymised templates)
│   └── web/                            # Next.js frontend (§19)
├── packages/template-spec/             # IB-T1.0 spec JSON (single source; read by api and docs)
├── infra/                              # Stage 1: render.yaml, Supabase setup notes (vercel.json is in apps/web, where Vercel reads it); Stage 2: Bicep
├── docs/                               # PLAN.md, template-spec.md, data-dictionary.md, adr/
├── .github/workflows/                  # ci.yml, deploy-staging.yml, deploy-prod.yml
└── pnpm-workspace.yaml
```

### 20.3 Application setup (`main.py`)

Lifespan creates the async engine and pool (size 10, overflow 10 per process) and the Blob client. Middleware order: request ID → structured request logging → `TrustedHostMiddleware` (allowed hosts from config) → `ProxyHeadersMiddleware` (trust Azure ingress) → CORS (only the web origin, credentials allowed) → security headers → rate limiting → Sentry. OpenAPI/Swagger UI disabled in production; in staging protected by login.

### 20.4 Interfaces kept for flexibility

```
class AuthVerifier(Protocol):
    async def verify_access_token(self, token: str) -> TokenPayload: ...
    async def issue_tokens(self, user: User, session: Session) -> TokenPair: ...
    async def revoke_session(self, session_id: UUID) -> None: ...

class FileStore(Protocol):
    async def put(self, path: str, data: bytes, content_type: str) -> str: ...
    async def get(self, path: str) -> bytes: ...
    async def signed_url(self, path: str, expires_in: int = 3600) -> str: ...   # SAS, read-only
    # no delete: files are retained; lifecycle rules move them to cool/archive tiers

class PriceSource(Protocol):
    name: str
    async def fetch(self, for_date: date) -> list[PriceRow]: ...
```

Phase 1 implementations: `AppJWTVerifier`, `SupabaseFileStore` (private buckets, signed URLs with 60-minute expiry), `LocalFileStore` for development and tests. `AzureBlobFileStore` (user-delegation SAS via managed identity) is built only for the Stage 2 move (§21.5).

### 20.5 Worker and jobs

- A separate container (`ib-worker`) runs the same image with `python -m app.worker`.
- Queue = `ib_jobs` table, claimed with `SELECT … FOR UPDATE SKIP LOCKED`; retries with backoff (3 attempts); jobs are idempotent.
- Job types: `process_upload`, `recompute_client`, `generate_report`, `expire_uploads`, `send_email`, `verify_audit`, `purge_sessions`, `load_market_data`.
- In Stage 2 scheduled jobs run as Azure Container Apps Jobs (cron), in Stage 1 in `ib-worker` (§21.0): market data (19:30, 21:30, 07:00 IST), AMFI NAV (23:00 IST), weekly master refresh, nightly audit hash-chain verification, nightly backup export.
- `recompute_client` keeps `ib_valuation_daily` current: after each commit, edit, restore, merge and price load, and every night for the last 7 days (early on Sunday from the start). It runs after all other waiting jobs.
- A release with a migration is put live in this order: stop `ib-worker`, migrate, deploy the API, deploy and start `ib-worker`.
- FastAPI `BackgroundTasks` are not used for business work (they are lost on restart).

### 20.6 Upload processing pipeline (code view)

```
process_upload(upload_id):
  bytes = file_store.get(path)
  wb    = openpyxl.load_workbook(BytesIO(bytes), read_only=True, data_only=True)
  spec  = template_versions.get(wb._meta.template_version)
  check_structure(wb, spec)                    → E-1xx
  client = identify_client(wb)                 → E-104 / new-client decision
  stale_check(wb._meta.data_version, client)   → W-002
  rows   = [normalise(sheet, row, spec) for each data sheet]      → E-2xx
  routed = route(rows)                         → E-206/207/208
  matched= instrument_matcher.match_all(routed)→ W-32x / D-32x
  issues = validators.run_all(matched, client) → W-3xx …
  changes= change_set.build(matched, current_state(client))
  persist(ib_upload_batches, ib_upload_changes, ib_upload_issues)
  upload.status = 'review_required'; audit UPLOAD_PROCESSED
```

Commit follows §10.7 in a single `async with session.begin()`.

### 20.7 Report generator

1. Gather data through the service layer into one content structure that both files are drawn from.
2. Draw the PDF with ReportLab (CREST branding, IBM Plex Sans, Indian formatting, page header/footer with watermark text).
3. Set the PDF metadata: Title "<Client> — Portfolio report — <date>", Author "CREST", Creator "IntelBook", Producer "IntelBook".
4. Excel: openpyxl values only, workbook properties creator/lastModifiedBy "CREST", sheets protected.
5. Store via FileStore in `ib-reports/<client_code>/<yyyy>/<report_id>.<ext>`; update `ib_reports`; return a 60-minute download link.
6. Unit test asserts that the PDF text, PDF metadata and Excel properties contain no AI attribution strings.

### 20.8 Coding standards

- Python: ruff (lint + format), mypy strict on `app/analytics` and `app/services`; no `float` in money code (lint rule).
- All database writes go through services that also call `write_audit()`; a test fails if a model is written without an audit row.
- No raw SQL with user input; SQLAlchemy parameters only.
- Comments and docstrings must not reference AI tools (§22.9).

---

## 21. Infrastructure and Integrations

IntelBook runs in two stages. **Stage 1** (Phase 0 to the onboarding of 2–3 clients) uses Supabase, Vercel and Render (§21.0). **Stage 2** is Azure (§21.1–§21.4). §21.5 describes the move. Wherever another section of this document names an Azure service, use its Stage 1 equivalent from §21.0 until the move.

### 21.0 Stage 1 platform: Supabase + Vercel + Render

| Concern | Stage 1 (now) | Stage 2 (Azure) |
|---|---|---|
| Database | Supabase PostgreSQL (Pro plan), region **Mumbai (ap-south-1)**; separate projects `intelbook-staging` and `intelbook-prod` | Azure Database for PostgreSQL — Flexible Server |
| Database exposure | **Data API (PostgREST) disabled** in project settings; RLS enabled on every `ib_` table with no policies; all privileges revoked from `anon` and `authenticated`; only the backend connects | VNet-only access |
| Connection | Supavisor pooler in **session mode** (port 5432) with SSL `require`; asyncpg (transaction mode is not used because it breaks prepared statements); app connects as the custom role `ib_app`, migrations as `ib_owner` (both created by Alembic) | Direct private connection |
| Login | In-house (M1), unchanged. Supabase Auth is not used (no sign-ups, no users in `auth.users`) | Same |
| File storage | Supabase Storage **private** buckets `ib-uploads`, `ib-reports`, `ib-backups`; `SupabaseStorageFileStore` implements `FileStore` using the service-role key **on the backend only**; signed URLs 60 min | Azure Blob (`AzureBlobFileStore`) |
| Frontend hosting | **Vercel** (Pro), Next.js, function region **bom1 (Mumbai)**, custom domain `intelbook.<crest-domain>` | Container App `ib-web` |
| Backend hosting | **Render** (Docker): web service `ib-api`, background worker `ib-worker` (also runs the nightly audit check, session clean-up, upload expiry and the daily price loads); **Singapore** region (Render has no India region); `alembic upgrade head` as the pre-deploy command | Container Apps |
| Same-origin API | Vercel rewrite `/api/*` → Render `ib-api`, so cookies and CSP stay same-origin | Same-domain routing |
| Secrets | Render and Vercel encrypted environment variables (`IB_JWT_SECRET`, `IB_FIELD_ENCRYPTION_KEY`, database URLs, Supabase service-role key, email API key, Sentry DSN); field-encryption key also in an offline sealed copy held by two Admins | Azure Key Vault |
| Email | Transactional email provider (e.g. Resend or SendGrid) behind an `EmailSender` interface; CREST sender domain with SPF/DKIM/DMARC | Azure Communication Services |
| Scheduled jobs | `ib-worker` | Container Apps Jobs |
| Monitoring | Sentry (web + api), Render and Vercel logs, Supabase logs and reports, external uptime check on `/health` every 5 min | Application Insights |
| Backups | Supabase daily backups (Pro) + **PITR add-on on prod before the first real client's data**; nightly encrypted `pg_dump` to `ib-backups` and to a second, CREST-controlled location | Flexible Server PITR + geo-redundant backup |
| Local development | Docker Compose: PostgreSQL (same major version as Supabase), MailHog; `LocalFileStore` on disk (Supabase CLI local stack optional) | Same |
| CI/CD | GitHub Actions: same checks as §21.3; merge to `main` → Render staging services + Vercel staging; tag `v*` → production after approval | §21.3 |

**Portability rules (enforced in code review).**
1. Standard PostgreSQL only; no `auth.*` or `storage.*` references in SQL, no Supabase-specific functions, no database webhooks, no Edge Functions, no Realtime.
2. All schema changes through Alembic; nothing created in the Supabase dashboard except project settings and buckets.
3. Extensions limited to `pgcrypto`, `pg_trgm`, `citext`, `btree_gist` (available on both platforms).
4. Files only through `FileStore`; email only through `EmailSender`; storage paths identical on both platforms (`<bucket>/<client_code>/<yyyy>/<id>.<ext>`).
5. The browser never talks to Supabase; no Supabase keys in frontend code or `NEXT_PUBLIC_*` variables.

**Data residency note.** In Stage 1 the data at rest (database, files, backups) is in Mumbai, but the API runs in Render's Singapore region, so client data is processed outside India in transit. Legal/compliance must confirm this is acceptable before the first real client's data is loaded (§29.2). If not, either move the API to Azure India early, or keep real client data off Stage 1 until the move.


### 21.1 Stage 2 (Azure): environments

| Environment | Purpose | Data | Resource group |
|---|---|---|---|
| Local dev | Developer machines (Docker Compose: Postgres 16, Azurite for Blob, MailHog) | Synthetic / anonymised only | — |
| Staging | Integration testing, UAT | Anonymised templates only | `rg-intelbook-staging` |
| Production | Live | Real client data | `rg-intelbook-prod` |

No real PAN, account numbers or client names exist outside production. No production data is copied to staging.

### 21.2 Stage 2: Azure services

| Service | Configuration (prod) | Purpose |
|---|---|---|
| Region | **Central India (Pune)**; geo-redundant backups paired to South India | Data residency (DPDP Act 2023) |
| Azure Database for PostgreSQL — Flexible Server | PostgreSQL 16, General Purpose D2ds_v5 (2 vCore, 8 GB), 128 GB storage auto-grow, private access (VNet), PITR 35 days, geo-redundant backup; zone-redundant HA from Phase 3 | Database |
| Azure Container Apps (VNet-integrated environment) | Apps: `ib-web` (Next.js), `ib-api` (FastAPI, min 1 / max 4 replicas), `ib-worker` (min 1); Jobs: `ib-migrate`, `ib-marketdata`, `ib-nightly` | Hosting |
| Azure Container Registry (Basic) | Images tagged with git SHA | Images |
| Azure Blob Storage (StorageV2, ZRS) | Private endpoint, no public access; containers `ib-uploads`, `ib-reports`, `ib-backups`; versioning and soft delete (30 days) on; lifecycle: cool after 365 days, archive after 730 days, **no deletion before 5 years** | Files |
| Azure Key Vault | Secrets: `IB_JWT_SECRET`, `IB_FIELD_ENCRYPTION_KEY` (PAN, MFA), DB password, ACS connection string, Sentry DSN; accessed via managed identity; purge protection on | Secrets |
| Azure Communication Services — Email | Custom sender domain (SPF/DKIM/DMARC on CREST's domain) | Invites, resets, job alerts |
| Application Insights + Log Analytics | 90-day retention (logs), alerts | Monitoring |
| Custom domain | `intelbook.<crest-domain>` with managed TLS certificate; API at `/api` on the same domain (same origin, simpler cookies and CSP) | Access |
| Network restriction (recommended) | Container Apps ingress IP allow-list: CREST office IPs + VPN | Defence in depth for an internal tool |

### 21.3 Stage 2: infrastructure as code and CI/CD

- Bicep templates in `infra/` create every resource; no manual portal changes in production except break-glass (documented and audited).
- GitHub Actions with OIDC federated credentials to Azure (no stored cloud passwords):
  - **ci.yml** (every PR): ruff, mypy, pytest (unit + integration against a Postgres service container), `alembic check`, eslint, `tsc --noEmit`, Vitest, Playwright (against Docker Compose), **no-AI-attribution check**, dependency audit (`pip-audit`, `pnpm audit`), container image scan. Merge blocked on failure.
  - **deploy-staging.yml** (merge to `main`): build images → ACR → run `ib-migrate` job (`alembic upgrade head`) → new revisions of api/worker/web → smoke tests.
  - **deploy-prod.yml** (tag `v*`, manual approval): same steps against production; previous revision kept for instant rollback.

### 21.4 Indicative monthly cost (prod + staging)

**Stage 1 (Supabase + Vercel + Render)**

| Item | Estimate (USD / month) |
|---|---|
| Supabase Pro, 2 projects (incl. base compute; prod on Small compute) | 50–75 |
| Supabase PITR add-on (prod, 7 days), from the first real client | ~100 |
| Vercel Pro (per developer seat) | 20–60 |
| Render: api + worker, staging and prod | 50–110 |
| Email provider, uptime check | 0–30 |
| Sentry (Team) | ~26 |
| **Total** | **≈ 150–400** (≈ 50–250 before PITR is switched on) |

**Stage 2 (Azure)**

| Item | Estimate (USD / month) |
|---|---|
| PostgreSQL Flexible Server, prod (D2ds_v5 + storage + backups) | 150–200 |
| PostgreSQL Flexible Server, staging (Burstable B1ms) | 15–25 |
| Container Apps (web, api, worker, jobs; both environments) | 60–120 |
| Blob Storage, ACR, Key Vault, Communication Services | 15–30 |
| Application Insights / Log Analytics | 15–40 |
| Sentry (Team plan) | ~26 |
| **Total** | **≈ 280–440** |

Rough figures for budgeting only; confirm current Supabase, Vercel and Render pricing, and the Azure Pricing Calculator for Central India, before provisioning (§31 item 7).

### 21.5 Migration from Supabase to Azure (Stage 2)

**When.** Decision gate after **2–3 clients are onboarded** (Phase 2 or 3): review cost, performance, compliance and data residency. Go ahead unless the product owner decides otherwise; move earlier if compliance requires it.

**Steps (rehearsed end to end on staging first).**
1. Provision Azure with Bicep (§21.2–§21.3); create Key Vault secrets with the **same** `IB_JWT_SECRET` and `IB_FIELD_ENCRYPTION_KEY` values (otherwise sessions and encrypted PANs break).
2. Run `alembic upgrade head` on the empty Azure database; confirm the Alembic revision matches Supabase.
3. Announce a freeze window (evening, IST); put IntelBook in read-only maintenance mode.
4. `pg_dump --data-only` of all `ib_` tables from Supabase → `pg_restore` into Azure; reset sequences.
5. Copy every object from the Supabase buckets to the Blob containers with identical paths; compare object counts and SHA-256 hashes against `ib_uploads.file_hash` and `ib_reports.file_hash`.
6. Verify: row counts per table, client totals per account against Stage 1, audit hash chain, a sample of PAN decryptions (Admin), and a template download and upload round trip.
7. Switch configuration (`FILE_STORE=azure`, `EMAIL_SENDER=acs`, database URL), deploy containers to Container Apps, switch DNS for `intelbook.<crest-domain>`.
8. Keep Supabase read-only for 30 days as a fallback, then take a final dump to `ib-backups` (kept at least 5 years) and close the projects.

**Rollback.** Until DNS is switched nothing changes for users. After the switch, rollback = point DNS back to Vercel/Render and reopen Supabase (only valid if nothing was written on Azure; otherwise fix forward).

**Downtime target.** 4 hours or less, outside office hours.

---

## 22. Security and Data Privacy

### 22.1 Authentication and sessions
As M1: invite-only, bcrypt, lockout, TOTP MFA mandatory for Admins, 15-minute access tokens in memory, rotating 7-day refresh tokens in HTTP-only Secure SameSite=Strict cookies, 2-hour idle and 12-hour absolute limits, server-side session revocation, role read from the database on every request.

### 22.2 Authorisation
Default-deny route dependencies (§16); Viewer masking in serializers; per-client restriction available; Admin actions need recent MFA (re-prompt if the last MFA was more than 12 hours ago) for: role changes, PAN reveal, restore, settings, merges.

### 22.3 Data residency and DPDP
- All production data at rest (database, files, backups) stays in India: Supabase Mumbai in Stage 1, Azure Central India in Stage 2. Stage 1 API processing in Render Singapore needs compliance sign-off (§21.0).
- Data minimisation: only data needed for portfolio management is stored (no bank login credentials, no Aadhaar).
- Staging and dev use anonymised or synthetic data only.
- Legal/compliance confirms the DPDP position and the client consent wording before go-live (§29).

### 22.4 Field-level encryption (PAN, MFA secrets)
- AES-256-GCM with a 256-bit key `IB_FIELD_ENCRYPTION_KEY` in Key Vault; random 96-bit nonce per value; stored as `key_version || nonce || ciphertext || tag`.
- Encryption/decryption only in the backend service layer, never in SQL.
- `pan_last_four` in plain text for display; `pan_hash` = HMAC-SHA256 with a separate key for duplicate detection.
- Full PAN only via `POST /holders/{id}/pan/reveal` (Admin, recent MFA), audited `PAN_REVEAL` with user, time and IP; Sentry alert on every reveal.
- Key rotation: add new key version, re-encrypt in a background job, retire old version; no downtime.
- Losing the key loses PANs: key is backed up in Key Vault with purge protection and in an offline sealed copy held by two named Admins.

### 22.5 Soft delete
No hard deletes from the application (`ib_app` has no DELETE privilege, except on `ib_valuation_daily` and `ib_performance_cache`, which hold only figures that can be worked out again). The only exception for entered data is permanent user delete (§5.1), done by the `SECURITY DEFINER` function `ib_delete_user()` owned by `ib_owner`, which applies the rules itself; `ib_app` may only execute it. Removal sets `is_deleted`, `deleted_at`, `deleted_by`, `deleted_reason`; Admin restore for every entity type.

### 22.6 Audit log integrity
- `ib_app` has only INSERT and SELECT on `ib_audit_log`; a trigger `deny_audit_mutation()` raises on UPDATE/DELETE for all roles.
- Every row stores `row_hash = SHA-256(prev_hash || canonical JSON of the row)`; a nightly job verifies the chain and alerts on any break.
- A database superuser can still bypass triggers; that access is limited to the break-glass Azure admin account (MFA, Entra ID, logged in Azure Activity Log), and the hash chain plus nightly export to `ib-backups` make tampering detectable.

### 22.7 Transport and storage
TLS 1.2+ everywhere (Azure default), HSTS; database reachable only from the VNet; Blob private endpoint, no public access, user-delegation SAS links (read-only, 60 minutes, single blob) generated on demand and never logged; Azure encryption at rest (platform keys) for database, Blob and backups.

### 22.8 Input and application security
- Uploads: magic-byte and structure check, size and row limits, macros rejected, `data_only=True` parsing (formulas not executed), zip-bomb guard (max uncompressed size 200 MB).
- Pydantic strict schemas with `extra='forbid'`; SQLAlchemy parameters only; React escaping, no `dangerouslySetInnerHTML`.
- Excel exports: values written as values; any text starting with `=`, `+`, `-`, `@` is prefixed with `'` (formula-injection guard).
- Rate limits: login 10/min per IP and per email; general API 600/min per user; uploads 10/min per user; report generation 20/hour per user.
- OWASP ASVS Level 2 checklist reviewed before go-live; dependency and image scanning in CI.

### 22.9 No AI attribution (STRICT RULE)

| Layer | Requirement |
|---|---|
| Application UI | No mention of AI, Claude or any AI tool in any label, tooltip, button, page title, metadata or HTML comment |
| Generated reports (PDF/Excel) | No AI attribution in content, footer, XMP metadata, producer, creator or document properties; author "CREST" |
| Downloaded files (template) | Author and last-modified-by "CREST" |
| Source code and comments | No references to AI tools in code, docstrings or comments |
| Commit messages | No `Co-Authored-By` AI trailers or any AI attribution line |
| Pull requests and release notes | No AI mention |
| Project documents | No AI attribution; document author "CREST" |

Enforcement: **mandatory** CI job `no-ai-attribution` scans the diff, commit messages, PR description, the generated template and sample PDF/Excel reports (content and metadata) for a maintained list of AI attribution strings and fails the build on any hit. Reviewers must also reject any such change.

---

## 23. Logging, Audit Trails and Monitoring

### 23.1 Application logging
- Structured JSON logs (request ID, method, path, status, latency, user ID, session ID) to Application Insights.
- Query parameters and bodies are not logged; tokens, passwords, PAN, SAS URLs and keys are redacted by a logging filter (tested).
- Level INFO in production, DEBUG in development. Log retention 90 days (Log Analytics); audit data lives in the database.

### 23.2 Business audit log events

| Group | Event types |
|---|---|
| Auth and users | LOGIN, LOGIN_FAIL, LOGIN_LOCKED, MFA_FAIL, LOGOUT, SESSION_EXPIRED, SESSION_REVOKED, USER_INVITE, USER_ROLE_CHANGE, USER_DEACTIVATE, USER_REACTIVATE, USER_DELETE, PASSWORD_RESET_SENT, PASSWORD_SET, MFA_ENROLLED, MFA_RESET |
| Data | CREATE, UPDATE, DELETE (soft), RESTORE, SNAPSHOT_EDIT, SNAPSHOT_RESTORE, FEE_CHANGE, INSTRUMENT_VERIFY, INSTRUMENT_MERGE, ALIAS_ADD |
| Uploads | UPLOAD_SUBMITTED, UPLOAD_PROCESSED, UPLOAD_FAILED, WARNING_ACKNOWLEDGED, MATCH_DECIDED, STALE_OVERRIDE, UPLOAD_COMMITTED, UPLOAD_DISCARDED, UPLOAD_EXPIRED |
| Exports | TEMPLATE_EXPORT, REPORT_GENERATED, REPORT_DOWNLOADED, AUDIT_EXPORT, UPLOAD_FILE_DOWNLOADED |
| Sensitive | PAN_REVEAL, SETTINGS_CHANGE, TEMPLATE_VERSION_CHANGE |
| System | MARKET_DATA_RUN, RECOMPUTE_DONE, AUDIT_CHAIN_VERIFIED |

Each row: who, when, IP, user agent, request ID, entity, client, before/after JSON, reason, batch ID. Readable only by Admins; retained indefinitely (minimum 5 years).

### 23.3 Monitoring and alerts

| Signal | Tool | Alert |
|---|---|---|
| 5xx errors, exceptions (PII scrubbed in `before_send`) | Sentry | Any new issue → email; > 10/hour → page |
| PAN reveal | Email to every active Admin (from `ib-worker`) | Always |
| Upload failures | App Insights | Failure rate > 5% in 1 hour |
| Job failures (market data, reports, recompute) | ib_jobs + email | Any final failure |
| API latency | App Insights | p95 > 1 s for 15 min |
| Database CPU / storage / connections | Azure Monitor | CPU > 80% 15 min; storage > 80% |
| Availability | App Insights availability test on `/health` every 5 min from India | 2 consecutive failures |
| Audit chain | Nightly job in `ib-worker` + email to every active Admin | Any break |

---

## 24. Error Handling and Edge Cases

### 24.1 Upload errors

| Condition | Behaviour |
|---|---|
| Not `.xlsx`, macros, too large | Rejected immediately with 400/413 (E-001/E-002/E-003); nothing stored |
| Blob Storage unavailable | 503 with retry button; nothing stored |
| Wrong or retired template version | E-101 on the review screen; commit impossible; link to download a new template |
| Worker crash during processing | Job retried (idempotent); after 3 attempts status `failed` with a message; user re-uploads |
| Duplicate file | W-001 |
| Concurrent commits for the same client | First wins; second gets 409 "Data changed since this review" and can re-run checks |
| Upload left in review > 14 days | Auto-discarded, audited |
| Client deleted while an upload is in review | Commit refused (409) |

### 24.2 Returns edge cases
See §12.4. All nulls display "Insufficient data" with the reason on hover.

### 24.3 API and network
- Standard envelope on every response; status codes per §17.1.
- Database pool exhausted or unreachable → 503; readiness probe fails so the replica is taken out of rotation.
- Rate limit exceeded → 429 with `Retry-After`.
- Frontend: TanStack Query retries once on network errors, never on 4xx; global error boundary in `(intelbook)/layout.tsx` with reload; toast on business failures; upload polling stops after 3 failures.

### 24.4 Edge cases from the reference workbook

| Case | Handling |
|---|---|
| PMS = stocks + bank balance + charges payable | Stocks in Equity, cash and payables in Cash & Others with the same Account Code; totals tied to PMS Summary (W-302). PMS Summary is never counted as holdings, so stocks are never double counted |
| Unlisted share valued at ₹0 | Equity row, Listed = N, asset class `unlisted_equity`, Current Value 0 allowed |
| Fractional MF units / offshore shares | NUMERIC(24,8) |
| USD holdings (US stocks, offshore fund) | Global & Offshore sheet with native values + FX; INR derived and stored; native return also shown |
| Same security spelled differently | ISIN-first matching + learned aliases; merge tool for duplicates |
| Unconfirmed ticker (RIIT) | Created `unverified` from the review screen; data-steward queue; merge or verify later |
| Non-advised holdings inside advised accounts | Advised (Y/N) per holding row; excluded from advised totals; W-314 informational |
| Same ETF in two accounts at different costs | Kept per account; consolidated view aggregates and flags overlap (W-308/W-309) |
| Different as-of dates per account | As-of Date per row; overview shows each account's date; dashboards flag accounts older than 35 days |
| Realised P&L printed separately on statements | Stored as "reported", never mixed with computed unrealised P&L |
| Values typed in lakh | Template is in rupees (stated in headers and Instructions); W-305 flags 10⁵× jumps |
| "Invested" derived in different ways | Template asks for Invested directly; if blank and Avg Cost given, computed (I-401); method kept in `extra` |
| `#REF!` and broken formulas | Only cached values are read; Excel error values → E-205; Summary sheet ignored |
| Rows deleted by mistake in Excel | Master/advisory rows never auto-deleted (Missing, unchecked); removed holdings shown in review with W-304 before commit |
| Someone uploads an old copy | Stale-file check (W-002) |
| Wrong client's file uploaded | Client ID check (`_meta` vs Client sheet, E-104); client name shown prominently on review |
| Corporate action (split/bonus) between snapshots | Large quantity change triggers W-303; Analyst acknowledges; exact handling in Phase 4 (`ib_corporate_actions`) |
| Holder or account renamed | Codes changed only in the portal by Admin; history preserved |

---

## 25. Non-Functional Requirements

### 25.1 Performance

| Metric | Target | Notes |
|---|---|---|
| Page load (client overview, cached assets) | LCP < 2 s | Desktop, office network |
| Read API endpoints | p95 < 500 ms | Client list, overview, snapshot detail |
| Template download | < 5 s | Pre-filled, reference-client size |
| Upload processing ≤ 1,000 rows | < 30 s to review screen | Worker |
| Upload processing 1,000–5,000 rows | < 120 s | Worker |
| Commit | < 10 s for 5,000 rows | One transaction |
| Returns for one client, all periods | < 5 s cold; < 300 ms from cache | |
| PDF report | < 20 s | Worker; download link returned |
| Daily market-data job | < 30 min end to end | Including revaluation |
| Concurrent users | 20 internal staff (Phase 1 baseline), 50 by Phase 3 | |

### 25.2 Availability and recovery
- Target 99.5% monthly in Phase 1–2 (single-zone database), 99.9% from Phase 3 with zone-redundant HA.
- Maintenance windows announced 48 hours in advance, 00:00–06:00 IST.
- **RPO 15 minutes** (continuous WAL backup, PITR); **RTO 4 hours**.
- Backups: Stage 1 — Supabase daily backups + PITR add-on on prod (before the first real client's data); Stage 2 — Flexible Server automated backups with PITR 35 days, geo-redundant. Both stages: plus a nightly logical export (`pg_dump`, encrypted) to `ib-backups` kept 1 year; quarterly restore drill on staging.

### 25.3 Scalability
- Phase 1: 50 clients, 750 accounts, 50,000 holding lines.
- Design: 500 clients, 5,000 accounts, 100,000 holding lines per month (≈ 1.2 M per year) on the same schema; scale by vertical database sizing, API replicas and indexes; read replica evaluated if p95 degrades.
- `ib_holding_lines` partitioning by year considered once it exceeds 10 M rows.

### 25.4 Data retention

| Data | Retention |
|---|---|
| Holdings, snapshots, advisory, fees | Indefinite (needed for historical performance) |
| Audit log | Indefinite, minimum 5 years |
| Uploaded files | Minimum **5 years** (SEBI Investment Adviser record keeping); cool tier after 1 year, archive tier after 2 years |
| Generated reports | Minimum 5 years; same tiering |
| Soft-deleted records | Indefinite (restorable) |
| Application logs | 90 days |
| Sessions | 30 days after expiry, then purged by the system job (sessions are not business records) |

Retention periods to be confirmed by compliance (§31 item 5).

### 25.5 Browser support and usability
- Chrome 120+, Edge 120+, Firefox 120+, Safari 17+ on desktop (1366×768 minimum). Mobile browsers not supported.
- Onboard a client with a filled template in < 30 minutes; monthly update of one client < 15 minutes.

---

## 26. Testing and Acceptance Criteria

### 26.1 Unit tests (backend)

| Component | What to test |
|---|---|
| Template spec / writer | Every sheet, header, dropdown and lock generated from spec; `_meta` correct; author "CREST"; no formulas outside Summary |
| Template reader / normaliser | Indian grouping, brackets, ₹, %, text dates, Excel serial dates, error values, blank rows |
| Validators | One fixture per rule code in §11 asserting code, sheet, row, column and message |
| instrument_matcher | ISIN, code, alias, fuzzy thresholds, candidates, merge-chain follow, normalisation |
| change_set | Added/updated/unchanged/removed/missing for each sheet type; same-date version vs new date |
| analytics | Modified Dietz with mid-period flows, chain-linking, annualising, FY boundaries, partial FY, BV ≤ 0, large flows, FX, fees with hurdle and HWM, XIRR vs Excel XIRR to 4 decimals |
| crypto | Encrypt/decrypt round trip, key versions, last-four, HMAC duplicate detection |
| security | JWT validation, refresh rotation and reuse detection, lockout, TOTP, idle and absolute limits |
| Reports | No AI strings in the PDF text, PDF metadata, Excel properties; internal sections never included |
| Pydantic schemas | Valid and invalid payloads for every request schema |

### 26.2 Integration tests (Postgres container)
- Upload → process → review → commit; database rows match the expected golden state.
- **Template round trip**: download pre-filled → upload unchanged → change set has only `unchanged` rows. Edit one value → exactly one `updated` row with correct old/new.
- Same account + date re-upload → version 2 current, version 1 superseded; restore creates version 3.
- Concurrent commit → second gets 409 and nothing is written.
- Audit: each auditable action produces the right event; UPDATE/DELETE on `ib_audit_log` raises; hash chain verifies.
- Role enforcement: every Analyst/Admin route called with a Viewer token → 403; a route without a role dependency fails the startup check.
- `ib_app` cannot DELETE from any table except `ib_valuation_daily` and `ib_performance_cache`; for users it can only execute `ib_delete_user()`, which refuses the acting user, a non-Admin actor, the last usable Admin, users other records point at and, in production, users who accepted their invitation.
- Soft delete and restore for clients, holders, accounts, holding lines, advisory items.

### 26.3 Golden tests
Anonymised filled templates (reference-client shape and three simpler clients) → expected database state and totals, kept in `tests/golden/` and run on every PR.

### 26.4 End-to-end (Playwright)
Login with MFA → create client → download blank → upload filled → review (decide a fuzzy match, acknowledge warnings) → commit → overview totals → download next update → change values → upload → review diff → commit → restore previous version → generate PDF report → download. Plus: Viewer cannot see upload/edit controls; idle timeout logs out.

### 26.5 Security tests
Unauthenticated → 401; Viewer write → 403; no `/signup` route exists; expired/invalid/reused tokens rejected; rate limits; upload of macro file, zip bomb and non-xlsx rejected; formula-injection strings exported safely; OWASP ZAP baseline scan on staging; dependency and image scans clean of high/critical issues.

### 26.6 Reference-client reconciliation (Phase 1 exit)
Load the reference client via a filled template (a one-off converter script from the existing workbook speeds this up). Assert per account and per sleeve: invested, current value and P&L equal the workbook's Dashboard within ₹1 per line and 0.1% per total; advised total excludes the 3 memo accounts and the non-advised holdings; PMS tie-outs pass or are explained in reconciliation notes.

### 26.7 Acceptance criteria by phase

**Phase 0**
- Supabase staging and production projects in Mumbai (Data API off, RLS on, private buckets), Render and Vercel services, email provider configured; CI green including the no-AI-attribution job.
- Admin can invite a user; the user sets a password, enrols MFA (Admin) and logs in; there is no sign-up route.
- Template IB-T1.0 spec signed off by the research team.

**Phase 1 (MVP)**
- Analyst downloads a blank template, fills it for a new client, uploads, reviews and commits; overview shows correct holdings and totals.
- Pre-filled round trip produces no changes; next-update flow works for a month-end.
- All §11 rules fire with the documented codes and messages; error-highlighted file downloads.
- Snapshot versions, restore and soft delete work for all entity types.
- In-portal edit requires a reason and creates a new version with audit before/after.
- Viewer sees data and reports but no upload or edit controls (UI) and gets 403 (API).
- PAN stored encrypted, shown as last four; Admin reveal is audited and alerted.
- Unverified instrument queue and merge tool work (RIIT case).
- Products, client investments and fee terms stored from the template; effective-dating works.
- Advisory items stored from the template and editable in the portal.
- Basic PDF and Excel report generated, archived and downloadable; no AI attribution in content or metadata; internal notes absent.
- Reference client reconciled (§26.6) and the team updates it only through IntelBook.

**Phase 2**
- Daily prices, NAVs, FX and benchmarks load automatically; failures alert; Admin can re-run.
- Marked valuations with stale-price badges.
- Returns for MTD, QTD, FYTD, YTD, FY quarters, 1M, 3M, 6M, 1Y, 3Y, since inception match hand-calculated test cases; gross and net; vs benchmark; method and quality labels shown.
- Edge cases display "Insufficient data" or caution icons correctly.
- Firm dashboard and product pages show AUM and returns across clients.
- Returns for a 3-year history (36 monthly snapshots) compute in < 5 s.

**Phase 3**
- Firm views board; client views override firm views.
- Action-plan board with status history; allocation plans versioned with plan vs actual.
- Overlap and concentration analytics; full report section picker including advisory and plan vs actual.

**Phase 4**
- Transactions sheet and portal entry; exact TWR and XIRR match Excel; FIFO lots; STCG/LTCG; tax-loss harvesting shortlist; corporate actions applied.

### 26.8 UAT
The research team tests each phase on staging with anonymised data using a written script (one per journey in §14); sign-off by the product owner is required before production release.

---

## 27. Deployment and Rollout Strategy

### 27.1 Deployment architecture
- Three Container Apps (web, api, worker) and scheduled Container Apps Jobs, all from images built in CI and stored in ACR.
- Migrations run as the `ib-migrate` job (`alembic upgrade head`) before new api/worker revisions are activated. Migrations must be backward compatible with the previous app version (expand → migrate → contract across two releases).
- Revisions: new revision receives traffic only after readiness passes; the previous revision is kept for instant rollback.

### 27.2 Phase 1 rollout
1. Provision Stage 1 staging and production (Supabase, Render, Vercel, email provider); secrets set as encrypted environment variables; DNS and certificates.
2. Run migrations; seed settings, products, benchmarks, instrument master.
3. Deploy to staging; UAT with anonymised templates.
4. Deploy to production; first Admin created by a one-off CLI command (`python -m app.cli create-admin`) run as a Container Apps job; all other users invited from the UI.
5. Pilot: reference client onboarded; holdings verified against source (§26.6).
6. 2–3 further pilot clients; then open to the full internal team.

### 27.3 Client onboarding stages
- Phase 1: reference client + 1–2 pilot clients; Analyst validates every output against the old workbook.
- Phase 2: 5–10 clients with automated returns.
- Phase 3: all active clients; old shared workbooks retired (archived read-only, no longer sent to clients).

### 27.4 Rollback
- Application: switch traffic to the previous revision (seconds).
- Database: every migration has a tested `downgrade`; destructive schema changes only in a later "contract" release; PITR restore for data incidents (RPO 15 min).
- Data mistakes: restore snapshot versions or soft-deleted records from Admin; nothing is lost.

### 27.5 Branching and release
Trunk-based: short-lived feature branches → PR (1 reviewer + CI) → `main` (auto-deploy staging) → tag `vX.Y.Z` (prod after approval). Release notes per tag, written by the team (no AI attribution).

---

## 28. Risks

| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| Team edits the template structure (renames, moves, deletes columns) | Medium | Medium | Locked headers and system sheets; structure check with clear messages; template version in `_meta` |
| Wrong client's data uploaded | Low | High | Client ID check `_meta` vs Client sheet; client name prominent on review; restore |
| Accidental mass change | Medium | High | Review with totals before → after; W-303/W-307; versions restorable |
| Instrument matching accuracy below target | Medium | High | ISIN-first; seeded masters; alias learning; data steward; manual decisions never auto-committed |
| Returns wrong in edge cases | Medium | High | Hand-calculated test pack; method and estimated labels; reported figures kept separate |
| Snapshot returns read as exact | Medium | Medium | "Estimated" labels; Cash Flows sheet; Phase 4 transactions |
| Field-encryption key lost | Low | Critical | Stage 1: env vars + offline sealed copy held by two Admins; Stage 2: Key Vault with purge protection; rotation procedure |
| Supabase → Azure migration problems | Medium | Medium | Portability rules (§21.0), Alembic-only schema, `FileStore`/`EmailSender` interfaces, full rehearsal on staging, verification checklist and rollback (§21.5) |
| In-house auth vulnerability | Medium | Critical | Well-reviewed libraries only (bcrypt, PyJWT, pyotp); security tests; ASVS L2 review; IP allow-list; short tokens |
| Data leak via shared download links | Low | High | 60-minute single-blob read-only SAS; links never logged; downloads audited |
| Azure region outage | Low | High | Geo-redundant backups; documented restore to South India (RTO 4 h stretch target) |
| Alembic migration fails in production | Low | High | Staging first; expand/contract; downgrade tested; maintenance window |
| AI attribution introduced | Low | High | Mandatory CI job, reviewer checklist, strict rule (§22.9) |
| Parallel Excel use continues | Medium | Medium | Phase 1 exit criterion; client reports only from IntelBook |
| Market-data source format changes | Medium | Medium | Source adapters isolated; failure alerts; manual price entry fallback |

---

## 29. Assumptions and Dependencies

### 29.1 Assumptions
1. Phase 1 needs no special scaling (≤ 20 concurrent users).
2. Supabase Mumbai (Stage 1) and Azure Central India (Stage 2) satisfy DPDP residency for data at rest; legal confirms before go-live, including Stage 1 API processing in Render Singapore.
3. Template IB-T1.0 is agreed with the research team before the upload processor is built (end of Phase 0).
4. All users have CREST email addresses; invite-by-email is acceptable.
5. Fuzzy matching is a fallback; the data steward builds aliases for common instruments during onboarding.
6. Reports are distributed to clients; their branding and disclaimer are approved by compliance before first use.
7. Market-data sources (NSE, BSE, AMFI, FBIL, index providers) may be used for internal valuation; a US price vendor is contracted before Phase 2.

### 29.2 Dependencies

| Dependency | Type | Owner | Needed by |
|---|---|---|---|
| Supabase organisation (Pro), Vercel team, Render workspace, GitHub repository | External | DevOps / Admin | Phase 0 start |
| Transactional email provider account and CREST sender domain DNS | External | IT | Phase 0 (invites) |
| Compliance sign-off on Stage 1 processing in Render Singapore | Internal | Legal / compliance | First real client data |
| Azure subscription, Central India quota, resource groups | External | DevOps / Admin | Stage 2 (after 2–3 clients) |
| CREST email domain DNS for ACS sender (SPF/DKIM/DMARC) | Internal | IT | Phase 0 (invites) |
| Template IB-T1.0 spec sign-off | Internal | Data steward + research | Phase 1 week 3 (upload processor) |
| Client ID format and existing client list | Internal | Product owner | Phase 0 |
| Anonymised sample templates (≥ 4 clients) | Internal | Data steward | Phase 1 week 2 |
| Field-encryption and JWT keys generated and stored (Stage 1 env vars + offline copy) | Internal | Admin / DevOps | Phase 1 go-live |
| Legal confirmation of DPDP residency and consent | Internal | Legal / compliance | Phase 1 go-live |
| Report branding and disclaimer approval | Internal | Compliance | First client report |
| Retention period confirmation | Internal | Compliance | Phase 1 go-live |
| US price vendor contract | External | Product owner | Phase 2 |

---

## 30. Implementation Roadmap and Team

### 30.1 Team

| Role | Phase 0 | Phase 1 | Phase 2 | Phase 3 | Phase 4 |
|---|---|---|---|---|---|
| Backend engineer (Python) | 2 wk | 8 wk | 5 wk | 3 wk | 6 wk |
| Frontend engineer (Next.js) | 2 wk | 8 wk | 3 wk | 4 wk | 3 wk |
| DevOps / QA (part-time) | 1.5 wk | 2 wk | 1 wk | 1 wk | 1 wk |
| Data steward / research ops (template, masters, UAT) | 1 wk | 2 wk | 1 wk | 1 wk | 1 wk |
| Product owner (CREST) | Ongoing: priorities, sign-offs, UAT acceptance | | | | |

### 30.2 Phase 0 — Foundations (2 weeks)

| Week | Backend / DevOps | Frontend | CREST |
|---|---|---|---|
| 1 | Supabase staging/prod projects (Data API off, buckets), Render and Vercel services, email provider; repo, CI skeleton incl. no-AI check; Alembic baseline (`ib_users`, `ib_sessions`, `ib_audit_log`, `ib_settings`) | Next.js scaffold, Tailwind/shadcn, layout shell, login page | Draft IB-T1.0 as a real `.xlsx` from the spec; confirm Client ID format |
| 2 | Auth: invite, login, MFA, refresh, logout, lockout; `require_role`; audit writer with hash chain; template spec JSON + writer (blank) | Invite / reset / MFA screens; auth store, interceptors, idle timer; Admin → Users | Walk-through of the template with the research team; **spec frozen** |

### 30.3 Phase 1 — MVP (8 weeks)

| Week | Backend | Frontend |
|---|---|---|
| 1 | Client/holder/account models, migrations, CRUD, PAN encryption; FileStore (Supabase + local); worker and `ib_jobs` | Clients list, new client, client overview shell, holder and account pages (read) |
| 2 | Instrument master models, seed loaders (NSE/BSE/AMFI), aliases; products, investments, fee schedules | Instruments pages; products list; account page fee terms |
| 3 | Template writer complete (current / next update, `_lists`, `_meta`, Summary); template reader + normaliser; structure checks | Download template menu; upload wizard steps 1–3 with polling |
| 4 | Routing, instrument matcher, validators (all §11 codes), change-set builder; `ib_upload_*` tables | Review screen: summary, totals, sheet tabs, diff cells |
| 5 | Commit algorithm, discard, reprocess, stale override, error-highlighted file; snapshot versioning and restore | Review: decisions, warnings, missing items, commit/discard dialogs; snapshot timeline and diff |
| 6 | In-portal edits (holdings, master, advisory) with reasons; advisory models + CRUD; valuation (entered) and consolidated endpoints | Inline edit with reason; advisory tabs (lists); consolidated holdings; KPI tiles and breakdowns |
| 7 | Admin endpoints (settings, template versions, audit search/export, restore, instrument verify/merge); report generator (PDF + Excel) and archive | Admin screens; reports screen and archive; restore UI |
| 8 | Reference-client load and reconciliation; performance test (5,000-row upload); security tests; bug fixing | E2E suite; accessibility pass; role-gating checks; UAT fixes |

**Phase 1 go-live checklist**
- Stage 1 production ready: Supabase prod (Mumbai) with PITR on, Data API off, RLS on; Render and Vercel production services; secrets set; nightly dump to a second location verified.
- Migrations applied; seeds loaded; first Admin created; users invited.
- Audit log append-only and hash chain verified; `ib_app` cannot delete (except users through `ib_delete_user()`); production's `ib_delete_user()` was created with `IB_ENVIRONMENT=prod`.
- Reference client reconciled and signed off.
- Generated PDF/Excel and template checked: no AI attribution in content or metadata; author "CREST".
- Monitoring alerts tested; restore drill done once on staging.

### 30.4 Phase 2 — Prices and returns (5 weeks)
Week 1–2: market-data sources, schedules, runs table, Admin status page, holidays. Week 2–3: marked valuation, `ib_valuation_daily`. Week 3–4: returns engine, fees (gross/net), benchmarks, performance cache and API; performance tab. Week 5: firm dashboard, product pages, value-over-time charts, alerts, UAT.

### 30.5 Phase 3 — Advisory portal (4 weeks)
Firm views board; action-plan board with history; allocation plan versions and plan vs actual; overlap and concentration analytics; report section picker with advisory sections; zone-redundant HA for the database.

### 30.6 Phase 4 — Transactions and tax (6 weeks)
Transactions sheet (template IB-T1.x) and portal entry; corporate actions; FIFO tax lots; realised P&L; exact TWR/XIRR; STCG/LTCG; tax-loss harvesting shortlist; actual fee transactions; CREST fee calculation.

### 30.7 Phase 5 — More inputs and client access (later)
Per Appendix B.

---

## 31. Open Items (do not block Phase 0 start)

| # | Item | Owner | Needed by |
|---|---|---|---|
| 1 | ~~Client ID format~~ agreed 16-Dec-2026: `CCL-000001`. Still open: Holder/Account Code conventions; the current client list | Product owner | Phase 0 week 1 |
| 2 | Final list of sleeves and benchmark per client type | Research | Phase 0 week 2 |
| 3 | US stock price vendor (and licence terms for all market-data sources) | Product owner | Phase 2 start |
| 4 | Product list agreed 16-Dec-2026 (§0.3). Still open: product types for Pinetree, Countercyclical and ARGA (PMS / offshore fund / AIF) and default fee terms for every product | Research | Phase 1 week 2 |
| 5 | Retention periods (proposal: 5 years minimum) | Compliance | Phase 1 go-live |
| 6 | Report branding and compliance-approved disclaimer | Compliance | First client report |
| 7 | Budget approval: Stage 1 ≈ US$150–400 / month; Stage 2 Azure ≈ US$280–440 / month (§21.4) | Management | Phase 0 (Stage 1); gate (Stage 2) |
| 10 | Stage 1 data-residency sign-off (API in Render Singapore) | Compliance | Before first real client data |
| 8 | ~~Whether Analysts may write firm views~~ agreed 30-Dec-2026: Analysts and Admins may. Still open: the concentration limits (none set until given) | Head of research | Phase 3 |
| 9 | Office IP addresses / VPN for the ingress allow-list | IT | Phase 1 go-live |

---

## Appendix A — Changes from v1.3 (resolution log)

v1.4 keeps v1.3's decisions and structure. The rows below are the points where v1.3 was contradictory, incomplete or had an error, and the rule now in force.

| # | Topic | v1.3 said | v1.4 rule |
|---|---|---|---|
| 1 | Azure timing | Azure from Phase 1 (§16) but "Azure go-live" in Phase 3 scope and "Decision Gate" in Phase 4 title; Azure Blob library marked "future" | Azure from Phase 1 everywhere; no decision gate (§0.3, §4.1, §21) |
| 2 | Backend hosting | "Docker + cloud run or VM" | Azure Container Apps (web, api, worker, jobs) (§21.2) |
| 3 | Password reset | Self-service link on login page (§5) vs no forgot-password (M1, Login screen) | No self-service link; Admin sends a 1-hour reset link (§5.1) |
| 4 | Role in JWT | "Not embedded" (M1) vs "encoded and re-verified" (§17) vs UI reads JWT | Role claim is a UI hint only; backend reads role from the database on every request (M1) |
| 5 | Access pending | First login creates a row with no role, but `role` NOT NULL and invite includes role | Role chosen at invite; no pending state; default deny per route (§5.1, §16) |
| 6 | User table name | `app_users` and `ib_users` both used | `ib_users` only |
| 7 | MFA | Required for Admins but no design or columns | TOTP with pyotp, encrypted secret, recovery codes, re-prompt for sensitive actions (M1, §18.3, §22.2) |
| 8 | Sessions | "Active sessions table" referenced but not defined | `ib_sessions` with refresh rotation, idle and absolute limits (§18.3) |
| 9 | Data model | §7 and §13 described two different models; §13 lacked natural keys, data_version, is_advised, INR/FX columns, offshore/US types, instrument status/merge, full fee terms | One model (§18) with every field the template and modules need |
| 10 | Missing tables | No cash flows, PMS summaries, change set, reports, prices, FX, benchmarks, valuation, performance cache, plan lines | All defined (§18) |
| 11 | Allocation plans | JSONB per instrument | Plan + lines by product or asset class (matches the template and plan vs actual) |
| 12 | Soft delete | No reason column | `deleted_reason` in standard columns |
| 13 | Settings | M11 tolerances differed from §13 seed rows | One settings table (§18.10) used by the rule codes in §11 |
| 14 | Future dates | Error (§10) vs warning (§19) | Error E-210; old dates warning W-211 |
| 15 | Invalid ISIN | Warning (§10) vs error (§19) | Error E-220 (leave blank if unknown) |
| 16 | Fuzzy match below threshold | Manual selection vs row blocked vs auto-create unverified | Thresholds 90 / 75 with decisions on the review screen; create-unverified is an explicit choice (§10.6) |
| 17 | Zero quantity | Stored as zero-quantity line vs warning | Quantity 0 = closed, shown as Removed; earlier snapshots keep history (M5) |
| 18 | Phasing | Products Phase 1 vs 2 vs absent; advisory Phase 1 vs 3; market data and transactions missing from roadmap; exact TWR in Phase 4 without transactions | One scope table (§4.1) and a matching roadmap (§30) |
| 19 | Return periods | MTD/QTD/FYTD vs 1M/3M/6M | Both sets supported (§12.2) |
| 20 | XIRR | pyxirr (M9) vs scipy brentq (§15) | pyxirr (Excel-compatible); scipy not needed |
| 21 | Viewer and reports | Matrix: Viewer generates; API: Analyst+ | Viewers may generate and download reports (§16, §17) |
| 22 | Data requests visibility | Viewer can read advisory (M7) but API Analyst+ | Viewers can read data requests; only reconciliation notes are hidden |
| 23 | Market-data status | Matrix cell "Analyst" | Admin and Analyst can view; only Admin re-runs |
| 24 | Report distribution | Assumption 7: external distribution out of scope | Reports are for clients and must be client-quality (M10, §29.1) |
| 25 | Retention | Uploads and reports 1 year then archived | Minimum 5 years (SEBI IA), tiered storage (§25.4) |
| 26 | RPO | 1 hour | 15 minutes (Flexible Server continuous backup) |
| 27 | Audit tampering | Trigger "prevents even DBA-level tampering" | Trigger + no-DELETE role + hash chain; superuser bypass acknowledged and controlled (§22.6) |
| 28 | Rate limit | 60 requests/min per IP (whole office shares one IP) | Per-user limits; strict limits only on login (§22.8) |
| 29 | Background work | FastAPI BackgroundTasks | Worker + `ib_jobs` queue (lost-on-restart risk removed) (§20.5) |
| 30 | Template sheets | "18 sheets" listing 19 | 19 visible sheets (0–18) + 2 hidden; full column spec (§9) |
| 31 | Template download | Signed URL to stored file | Streamed on request (no stored copies of client data), audited |
| 32 | Scale | Phase 1: 50 clients, 100 accounts | 50 clients, 750 accounts, 50,000 lines (§25.3) |
| 33 | Route `/` vs `dashboard/` | Inconsistent | `/dashboard`; `/` redirects |
| 34 | `/instruments/unverified` | Conflicts with `/instruments/{id}` | `/instruments?status=unverified` |
| 35 | COEP header | `require-corp` | Not set in Phase 1 (breaks Sentry/fonts) |
| 36 | AI-attribution check | "CI may optionally include" | Mandatory CI job (§22.9) |
| 37 | Leftover text from another project | "already included in pyproject.toml", "proven in production", "inherits from main.py", typos | Removed; libraries listed explicitly (§20.1) |
| 38 | Encryption key name | `IB_PAN_ENCRYPTION_KEY` for PAN only | `IB_FIELD_ENCRYPTION_KEY` for PAN and MFA secrets, versioned for rotation (§22.4) |
| 39 | Missing content from v1.2 | Template columns, edge cases, market-data sources, statement-import design, open items, budget, reference-client test | Restored and expanded (§9, §13, §24.4, §26.6, §31, §21.4, Appendix B) |

---

## Appendix A2 — Changes in v1.5

| # | Topic | v1.4 | v1.5 |
|---|---|---|---|
| 1 | Database (early stage) | Azure Flexible Server from Phase 1 | Supabase PostgreSQL (Mumbai) in Stage 1; Azure after 2–3 clients |
| 2 | File storage (early stage) | Azure Blob | Supabase Storage private buckets via `FileStore` |
| 3 | App hosting (early stage) | Azure Container Apps | Vercel (web) + Render (api, worker, cron) |
| 4 | Secrets (early stage) | Key Vault | Render/Vercel encrypted environment variables + offline key copy |
| 5 | Email (early stage) | Azure Communication Services | Transactional email provider via `EmailSender` |
| 6 | Login | In-house | In-house (unchanged); Supabase Auth not used |
| 7 | Decision gate | None | Azure move reviewed after 2–3 clients (§21.5) |
| 8 | Supabase features | — | Only Postgres + Storage; Data API off, RLS on, no Supabase client in the browser |
| 9 | Cost | Azure only | Stage 1 and Stage 2 estimates (§21.4) |

---

## Appendix A3 — Changes in v1.6

| # | Topic | v1.5 | v1.6 |
|---|---|---|---|
| 1 | Client ID | `CR-` + 4 digits (proposed) | `CCL-` + 6 digits, agreed; never reused (M2) |
| 2 | Client classification | One client type only | Client type kept; plus business lines RIA / PMS / Outer PMS with a category per line (`ib_client_business_lines`, M2, §18.4) |
| 3 | Products | ARGA, Pine Tree, Counter Cyclical, Maximal, Alt PMS | RIA Only; CREST Value Fund, Alpha Yield Fund; Pinetree, Countercyclical, ARGA, Maximal, Alt, Others; `ib_products.business_line` (M8, §18.7) |
| 4 | File storage | Phase 1 implementations named Azure Blob and local | Supabase Storage (and local for development and tests) until the Azure move; no Azure store is built before Stage 2 (§20.4, §21.5) |

---

## Appendix B — Later Phase: Direct Statement Import

Once the template flow is stable (after Phase 2), IntelBook will also read source statements directly: CREST AA report, broker holdings (Zerodha, ICICI Direct, etc.), MF platforms and CAS, IndMoney, and each product's statement (CREST Value Fund, Alpha Yield Fund, Pinetree, Countercyclical, ARGA, Maximal, Alt). Later: CSV, PDF and screenshots.

**Design (already reflected in the code structure).** The import pipeline is staged:

```
reader (per source) → canonical rows → route → match → validate → change set → review → commit
```

A new source only needs a new **reader** that outputs the same canonical rows the template reader produces (`services/imports/` is shared). Everything after canonical rows — matching, validation, review screen, commit, audit — is reused unchanged. Snapshots from statements carry `source = 'statement'`.

**Rules needed at that point.**
- **Source of truth per account**: each account declares which source owns its holdings (e.g. PMS account → product statement), so the same stocks are never loaded twice from a demat file and a PMS statement.
- **Holding-level exclusion rules**: e.g. exclude non-advised schemes from an MF platform file, or mark them memo automatically.
- **Carry-forward of manual supplements**: lines that a statement never contains (e.g. an unlisted share) are copied forward from the previous snapshot and flagged.
- **PDF/screenshot extraction**: extracted rows always go to the review screen; nothing is committed without a human decision; the original file is stored like any upload.
- **Account Aggregator**: consent-based pull of holdings via a licensed AA, mapped to canonical rows; requires separate legal review.
- **Client read-only logins (Phase 5)**: separate role `client_viewer` limited by `ib_user_client_access`, no internal content, MFA mandatory.
