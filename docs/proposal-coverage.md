# Proposal coverage

Checked against *DataPilot AI Comprehensive Product & Technical Proposal v1.0* (10 October 2026), section by section,
on 27 October 2026 from the code, tests and what the project owner has run in Azure.

Status words, used strictly:

- **Verified**: run by the project owner on the real service (Azure, Databricks, Power BI Desktop).
- **Tested**: automated tests pass locally (SQLite, and real PostgreSQL in CI), no real external service involved.
- **Partial**: some of the requirement exists; what is missing is listed.
- **Not built**: nothing exists. Where it cannot be built without something only the owner has, that is said.

## 3. Modules

| Module | Status | Detail |
|---|---|---|
| Onboarding and workspaces | Partial | Registration, organisation name, currency, time zone, users, roles, **business description** (at sign-up and in Settings, never copied into the audit trail) and **consent capture** (terms/privacy version and time per person; `REQUIRE_CONSENT=true` makes sign-up refuse without it; `GET/POST /consent`): **Tested locally**. Plan limits exist (placeholders). **Separate workspaces** built as fully isolated data spaces (each its own tenant: sources, metrics, dashboards, people, audit, quotas) that one person can belong to, with a different role in each, create (up to 5 as administrator) and switch between; the workspace named in the token is re-checked against membership on every request, so a forged claim grants nothing: **tested locally** (5 tests). A banner now asks people to accept updated terms when `TERMS_VERSION` changes (it does not block use). An existing account can be invited into another workspace; it must sign in as the invited address to accept (tested). An **All workspaces** overview lists each workspace you belong to with the latest weekly summary headline, triggered alerts and source count (only what any member there can already see; nothing is combined or queried across workspaces; tested). Not built: combined figures across workspaces |
| Source management | Partial | CSV, XLSX, TXT, JSON, JSONL: **Tested** locally. In Azure the web app opens and works (owner), the storage layer was checked directly, but an upload through ClamAV and the worker has **not yet been confirmed** since the Azure Files fix. XML upload: **Tested** (hardened parser, see below). **Web address connector**: a public https file fetched on demand (`POST /data-sources/{id}/sync`, "Fetch now") or every N hours by the worker, through the same validation, malware scan, quotas and ingestion as an upload; an unchanged file (same checksum) is skipped; failures show in Source health: **Tested** with a mocked network only, **not run against a real website**. **Paginated JSON APIs** (next-link, page-number or cursor; up to 50 pages, same address checks and size cap per page, combined into one file and ingested like an upload; credentials stay with the first server): **tested locally with a mock server**. **PostgreSQL database source** (a table or one SELECT, read-only session, TLS, 30 s statement timeout, size cap, public hosts only and re-checked at connection time, login sealed and never returned): **tested locally against a real PostgreSQL and a fake driver**; not tested against a customer database over the internet. Not built: MySQL/SQL Server/Oracle drivers, OAuth flows (token refresh), incremental cursors saved between runs (each fetch reads all pages). Schema history: **Tested** |
| Automated data engineering | Partial | Schema inference, profiling, mapping suggestions with confidence, quarantine, reconciled counts, retries with backoff, quality checks: **Tested**; administrators can change the thresholds (blank-value warn/fail limits, quarantine limit, stale-after days, and warn/fail/off for negative sales and repeated order IDs) under Settings > Data-quality limits, validated, audited, applied to files and models built afterwards (earlier results are not recalculated): **Tested** (API + browser). **Customer-written rules** (column + one of seven fixed checks: not blank, min, max, one of, unique, not in future, not before; warn or fail; up to 20; try-before-save; results appear with the other quality results at the next model build): **tested locally**. They are structured, never free SQL. One cross-column check exists (cost not above sales). Not built: cross-table rules and free-form expressions. Sales files accumulate with upsert by order ID (latest file wins, reported): **Tested**. Lineage view: see section 17-18. Not built: watermarks / API cursors / CDC, snapshots |
| Business intelligence | Partial | Home dashboard tiles, monthly trend, automatic insights and anomaly flag, "why did it change" driver analysis, saved reports: **Tested**. **Dashboards** page: saved dashboards of up to 12 tiles (approved metrics with trend, saved reports, change explanations), an overview created in one click, created automatically once, together with starter saved reports (net revenue by month, product and region, and why it changed) and a management summary, when an organisation's first sales file is modelled (deleted starters are not recreated); every tile recalculated through the same approval gate each time it is opened (a tile whose metric was withdrawn says so instead of showing a stale number), up to 20 per organisation, included in the organisation export: **Tested** (API + browser). **New:** saved reports can be e-mailed to the person who saved them weekly or monthly (or "e-mail me now"), re-checked through the governed engine under their current role at send time; dashboards can be rearranged (earlier/later, remove) and renamed (`PUT /dashboards/{id}`): **tested locally**. Not built: free drag-and-drop positioning, industry templates other than retail |
| Conversational analytics | Tested | Structured plan, governed metrics, safe SQL, provenance, caveats, refusals: **Tested**; planner **Verified** live 29/29. **Conversations** with follow-ups ("and by region?", "same for gross profit", "what about the last 3 months"): read by rules as a change to the previous plan, shown back as "Understood as: ...", same validation and refusals as any question; private to their owner. Answer **feedback** (helpful / not helpful with a reason; administrators see it on Activity). **CSV export** of an answer (administrators and analysts only, re-runs the plan so approval is re-checked, formula-safe, rate-limited, logged). Chats are in the organisation export and erased with the person, the organisation and by retention. Follow-ups never go to the Azure OpenAI planner (rules only, by design); the 29 live planner cases are single questions and do not exercise them, so follow-up quality is covered by the API and browser tests only |
| KPIs, scorecard and report library | Tested | Customer-defined KPIs: an approved metric, or one divided by another (gross margin, average order value), with a monthly target, direction, at-risk threshold and owner (`/kpis`, analyst or admin to define, everyone reads). Judged on complete months through the governed engine, so classification and approval apply per viewer. Scorecard shows value, change, attainment and the last 6 months; can be saved as a report and e-mailed weekly/monthly. A **report library** (`/reports/library`, 16 ready-made reports in Revenue, Profit, Customers, Orders, Explain) adds one at a time and shows which still wait for an approved metric: **tested locally**. Not built: quarterly/yearly targets, target phasing, KPI alerts |
| Business recommendations | Tested | `GET /recommendations`, shown on Reports: each has evidence, baseline (previous period), confidence with the reasons counted, caveats and what to check. Types: fall, rise, a group with nothing this period, unusual month, data problems (listed first). Fixed wording over governed numbers, so no model writes a figure; it says where numbers moved, not why. Confidence is a simple count of stated reasons, **not a statistical probability**. **New:** each recommendation on a money metric shows its impact in money (monthly gap, and 12 months if unchanged, labelled as arithmetic), people can mark it acted on / dismissed / reopened with a note (`PUT /recommendations/{id}/status`, audited, counts shown), and `GET /forecast` gives a straight-line projection with an 80% range and plain caveats (refuses under 6 complete months): **tested locally**. Forecast also has a seasonal method (same month last year scaled by year-on-year change, needs 24 months in a row; chosen automatically when available). Not built: causal forecasting, and measuring automatically whether an action worked |
| RAG knowledge assistant | Tested | Hybrid keyword + vector retrieval, cited answers, tenant isolation: tested on PostgreSQL + pgvector (**Verified** vector queries on Azure PostgreSQL). Azure AI Search backend not built (pgvector is allowed by the proposal) |
| Monitoring and alerts | Partial | Threshold alerts checked by the worker, one log entry per state change, Home banner: **Tested**. **Source health** (failed refresh while it is the latest attempt, changed schema with what changed, file missing when an expected cadence is set) on Data Sources and Home; the worker records each new issue once in the Activity log: **Tested** (API + browser). **Management summary**: created weekly by the worker (last Monday-Sunday) and on request; month-on-month movements from approved metrics, that week's uploads/questions/alerts, what needs attention, caveats; no model writes any number: **Tested**. **E-mail delivery** of alert changes and the weekly summary to the workspace administrators (off by default, per-workspace switches in Settings, needs the SMTP settings; counts only in the audit): **tested locally with a fake mail server, not with a real one**. **Chat delivery** (a Teams or Slack incoming-webhook address: sealed at rest, never shown again, public https only, redirects not followed) for the same notifications, plus a "Send a test" button: **tested locally with a fake destination** |

## 4-7. Architecture, ingestion, medallion, dbt

| Item | Status | Detail |
|---|---|---|
| Next.js + FastAPI + PostgreSQL + ADLS Gen2 | **Verified** | Running in Azure Container Apps; ADLS and PostgreSQL checked by `scripts/test_azure_resources.py` |
| Starter profile (DuckDB) | Tested | One file per tenant on an Azure Files share in Azure. SMB has no byte-range locks; worker and API open the file one after the other. Not load-tested |
| dbt Core retail template | **Verified** | `dbt build` 8/8 pass (dbt 1.12 + DuckDB), also in CI. Other warehouses not tested. Snapshots (product and customer history) and exposures added and built locally (`dbt build` 23 pass) |
| File validation, size/parser limits, checksum | Tested | XML: DOCTYPE and entity declarations are refused before parsing and again by the parser (XXE and entity-expansion attacks tested); depth, element and column caps |
| Malware scanning of uploads | Tested | Against a **fake** ClamAV only; a real daemon has not been tried |
| Bronze / Silver / Gold | Tested | |
| Databricks adapter, Unity Catalog, PySpark template | Partial | Connection **Verified** live ("ALL Passed"). Schema-per-tenant build, dimension build and accumulate path: mock-tested only |
| Fabric (Pipelines, Dataflow Gen2, Lakehouse, Direct Lake) | Not built | Needs the owner's licensed Fabric capacity. Guidance in `docs/architecture/fabric-powerbi.md` |

## 8. Semantic layer

| Item | Status | Detail |
|---|---|---|
| Metric registry with approval gate, required-input check, version | Tested | Built-in metrics are now approved automatically when their columns exist (admin can switch off); custom metrics always need an administrator |
| Owner, unit, default filters, effective date, example questions, `metric_dimensions` | Built | Owner, unit, example questions (edit without changing the definition). **Default filters (up to 3, equality) and an effective date range** are part of the definition: `PUT /metrics/{name}/scope` (admin) raises the version and sets the metric back to needing approval; applied in the one query compiler, shown as a caveat and in provenance, built into the Power BI measure and the lineage trace: **Tested locally**. Not stored: a separate `metric_dimensions` table |

## 9. Power BI

| Item | Status | Detail |
|---|---|---|
| Generated model + DAX | **Verified** | 350 / 3 / 140 in Power BI Desktop. The generator now also emits dimension tables with relationships, a date table, YTD / prior-year / year-on-year measures and a Region RLS role **template**: these additions are generated and unit-tested but **not yet opened in Power BI Desktop**. Not built: OLS, deployment pipelines |

## 10-13. AI, RAG, MCP, evaluation

| Item | Status | Detail |
|---|---|---|
| Ten-step request lifecycle | Tested | Server-side tenant, hard refusals before the model, plan validated, SQL validated (single SELECT, allowlist, LIMIT), read-only execution, provenance, audit |
| Gold-question set and gates | Partial | 33 planner cases (the first 29 **Verified** live; the four added since have not been run live) plus a security regression suite. `scripts/eval_planner.py --record` now saves a result file per release (commit, mode, per-case result, planner used, median/slowest latency, repeated runs) and flags regressions against the previous file; stored as files in `docs/evaluations/`, not a database table. A rules-only baseline is recorded (31/33). **No live record exists yet**: the owner must run it with the Azure key. Not measured: token counts and cost |
| MCP tools | Tested | 12 read-only tools cover all 8 the proposal names (`ask_data` is its `run_approved_query`). Not tested with a specific MCP client app |
| Copilot readiness | Not built | Needs Fabric/Power BI licensing |

## 14. Metadata database and API

Present: tenants, users, memberships, identities, data_sources, source_files, ingestion_jobs, schema_versions, datasets, quality results, metrics, reports, alerts, analytical_queries, audit_events, documents, chunks, deletion log.

Not built as tables: `data_models`, `model_dependencies`. `workspaces` are tenants (see section 5). `data_quality_rules` are stored as JSON on the organisation record (thresholds and customer-written rules, see section 5), `metric_dimensions`, `ai_evaluations`. Added: `conversations`, `conversation_messages` (with feedback), `summaries`, `dashboards`.

API gaps against the illustrative list: `POST /data-sources/{id}/sync`. `POST /conversations/{id}/messages`, `POST /messages/{id}/feedback`, `GET /messages/{id}/export.csv`, `GET /feedback/summary` now exist. `GET /data-sources` and `POST /analytics/preview` now exist.

## 15. Frontend

Present: Home, Data Sources (with datasets, quality panel, joins, schema versions), Business Metrics, Ask Your Data, Reports, Alerts, Activity (with jobs and usage), Settings (with people and two-step sign-in), browser-tested.

Ask Your Data is now a chat (follow-ups, history, feedback, CSV download). Dashboards page: **Tested**. **Invitations** (one-time link, hashed token, 7-day expiry, revoke; e-mail through any SMTP server, or the link is shown to the administrator when none is set) and a **Sign in with Microsoft** button (ID-token flow with state + nonce, verified by the API) are built and **tested locally** (API tests, type-check, production build). Not tested against a real Entra app or a real mail server: that needs your app registration and SMTP account (`docs/operations/sso-and-email.md`).

## 16. Security and UK compliance

| Control | Status | Detail |
|---|---|---|
| Tenant isolation, roles, lockout, rate limits, headers, production guard | Tested | |
| Two-step sign-in, and organisation policy requiring it | Tested | Browser-tested. Not tested against a real identity provider |
| OIDC / Entra | Partial | Token exchange tested against a **fake** provider; no sign-in button; see `docs/security/oidc-entra.md` |
| Secrets | **Verified** | Key Vault via managed identity in Azure |
| TLS, encryption at rest | Azure defaults | Customer-managed keys not configured |
| Log redaction | Tested | |
| CSV formula injection | Tested | |
| SSRF protection | Tested | `services/netguard.py`: https on 443 only, no credentials in the address, local-style names refused, every resolved address must be public (private, loopback, link-local/metadata, CGNAT, multicast, IPv4-in-IPv6 all refused), connection pinned to the checked address (DNS rebinding), redirects followed by hand (max 3) and re-checked each hop, proxy settings ignored, size cap on the decoded body, time limit; query strings (pre-signed tokens) kept out of audit and HTTP logs. Mocked DNS and HTTP in tests; not penetration-tested. Egress filtering at the network level (Terraform/NSG) is still advisable and not built |
| Field-level restrictions and data classification | Built | Each field (product, region, customer, category, segment) and each metric can be public, internal, confidential (analyst and above) or restricted (admin only), set in Settings or `PUT /classification`; enforced where every query is compiled, so chat, reports, dashboards, alerts and previews follow it: **Tested locally**. Not built: column-level masking inside uploaded raw files, or per-person exceptions; the salary/payroll refusal rule remains |
| Export, deletion, erasure, retention | Tested | ADLS/Databricks deletion paths not run against real services; backups outside this control |
| DPIA, privacy notice, DPAs, subprocessor and transfer assessments | Not built | Needs the owner and legal/privacy advice. Not something code can supply |

## 17-18. Operations and cost control

| Item | Status | Detail |
|---|---|---|
| Observability (request IDs, JSON logs, spans) | Tested | Not checked against a real Application Insights resource |
| Terraform for the data layer and hosting | **Verified** | Applied by the owner. Missing: private networking, custom domain, WAF |
| CI | Tested | GitHub Actions: api, web, PostgreSQL + pgvector, dbt, and (new) **image build + Trivy scan** (fails on fixable CRITICAL/HIGH) and a manual **smoke-test** workflow (`scripts/smoke_test.py`: sign up, upload the reference file, net revenue 350 / gross profit 140, delete). Separate environments: Terraform workspaces and `environments/*.tfvars`, with promotion steps in `docs/operations/environments.md`. **Not run yet in GitHub or Azure**: the scan job and the smoke test are untested until you run them; no staging environment exists yet |
| Runbook, rollback, incident response | Partial | `docs/operations/runbook.md`; `docs/operations/incident-response.md` is a **starter outline** (not legal advice; contacts table blank for the owner). **New:** `rollback.md` (application, database, storage) and `incident-drill.md` (three drills with a record table). Written, **not yet drilled**: run Drill A in staging and record the time |
| Tiers, quotas, per-tenant limits | Tested | Plan per organisation (starter / growth / advanced / enterprise) with limits on uploads, rows loaded, questions per day, people and documents; 429 with a clear message at the limit, warning from 80%, shown in Usage and on Home. The numbers are **placeholders, not validated pricing**; the plan is set by the service owner (no customer endpoint). Not built: AI token and embedding budgets, storage-size and compute-cost tracking, billing |
| Lineage source -> model -> metric -> report/alert -> answer | Tested | `GET /lineage` (graph) and `GET /lineage/metrics/{name}` (column-by-column trace to the uploaded file with its checksum, the models built, definition and version, reports/alerts/answers that use it); shown under Business Metrics > Show lineage. Unmapped inputs are reported, never hidden. Not built: lineage for dashboards and for dbt model dependencies |

## 21. Acceptance scenario

| Step | Status |
|---|---|
| Upload sales, products, customers | Tested + browser locally; **not yet confirmed in the hosted app** (see above) |
| Review schemas, relationships, quality issues; approve mappings; build models | Tested + browser |
| Publish metrics, dashboard | Tested + browser (350 / 140) |
| Revenue or profit answer matches the reference | Tested + browser; **Verified** in Power BI Desktop |
| Trace the answer to source and definition | Tested |
| Unauthorised user cannot reach restricted data | Tested (tenant isolation, roles, two-step policy) |
| Refresh failure recovers without silent record loss | Tested (retries; counts reconcile) |

## 24. Success metrics

**Built:** `GET /analytics/product` (admin; Settings shows it) gives activation (uploaded, modelled, dashboard, asked), minutes to first upload/dashboard/answer, active people 7/30 days and per week, and cost to serve (questions, rows, AI tokens); `scripts/product_report.py` aggregates across organisations for the service owner. **Monthly AI token budgets** per plan (placeholder numbers) are counted from model responses; when used up the planner falls back to the built-in rules. Not built: billing or price per token. All **tested locally only**.

## Priorities for what is left

1. ~~Cost controls: quotas~~ (done, see section 17-18; token budgets and billing still open).
2. ~~Complete the MCP tool set~~ (done).
3. ~~XML upload~~ (done).
4. ~~Lineage view~~ (done).
5. ~~Weekly management summary~~ (done, in-app) and ~~a Dashboards page~~ (done).
6. ~~Conversations (follow-up context), answer feedback and answer export~~ (done; LLM-assisted follow-ups would need a live evaluation run).
7. ~~Written recommendations~~ (done) and ~~web address connector with SSRF protection~~ (done; optional sign-in with a bearer token, user name and password, or one API-key header: sealed at rest, write-only, sent only to the first address over https and never to a redirect, never in the audit log; **tested locally**).
8. Things that need the owner: Fabric capacity, a real identity provider, a mail sender, legal review (DPIA), private networking.
