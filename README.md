# Enterprise AI Platform — Backend (Phase 4)

FastAPI backend for the Enterprise AI Platform.

**Phase 1:** Department Router → stub agents → mocked Claude  
**Phase 2:** Local login + thin JWT + **live DB RBAC** (Postgres)  
**Phase 3:** **RA cashout reconciliation engine** (deterministic — no LLM)  
**Phase 4:** **Internal RAG** for **HR / BD / Compliance / Audit** (hybrid retrieval + department security)

> Finance RAG and the Finance Deterministic Calculation Engine are deferred.
> Live Claude remains optional (`CLAUDE_CLIENT_MODE=mock` by default).
> Local password auth remains **temporary** until Microsoft Entra ID replaces
> the identity provider (see below).

**What shipped:**
- Phase 3 inventory → [PHASE3_CHANGES.md](PHASE3_CHANGES.md)
- Phase 4 inventory → [PHASE4_CHANGES.md](PHASE4_CHANGES.md)
- Local Search/Ask + Sentence Transformers → [LOCAL_DOCUMENT_INTELLIGENCE.md](LOCAL_DOCUMENT_INTELLIGENCE.md)

## Requirements

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Docker + Docker Compose (Postgres 17 with pgvector + API)

## Quick start

```bash
cp .env.example .env
uv sync --group dev

# Start Postgres + Ollama (Ask model pulled by ollama-init / up.ps1)
docker compose -f deployment/docker/docker-compose.local.yml up -d postgres ollama

# Migrate (permission catalog + starter User/Manager roles)
uv run alembic upgrade head

# First Superadmin (global role, no department)
uv run python scripts/bootstrap_admin.py

# API
uv run uvicorn app.main:app --reload --port 8001
```

Open http://localhost:8001/docs

### Login + agent query

```bash
# Login (Superadmin — IAM only; create a department user for agent/Knowledge routes)
curl -s -X POST http://localhost:8001/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@example.com","password":"ChangeMeAdmin123!"}'

# Agent query (Bearer access token; JWT department must match path)
curl -s -X POST http://localhost:8001/agents/finance/query \
  -H "Authorization: Bearer <access_token>" \
  -H "Content-Type: application/json" \
  -d '{"query":"What is our Q1 outlook?"}'
```

Authoritative paths (no `/api/v1` prefix):

- `POST /auth/login`, `POST /auth/refresh`
- `POST /auth/admin/users`, `PATCH /auth/admin/users/{id}`
- `POST/GET /auth/admin/departments`, `PATCH /auth/admin/departments/{id}`
- `POST/GET /auth/admin/roles`, `GET /auth/admin/permissions`
- `POST /auth/admin/roles/{id}/permissions` body: `{"permission_keys":["..."]}`
- `POST /auth/admin/roles/{id}/apply-template` body: `{"template":"finance_fullaccess"}`
- `DELETE /auth/admin/roles/{id}/permissions/{permission_key}`
- `POST /agents/{department}/query`
- `POST /revenue-assurance/reconciliation/run` (**202**, runs in the background — poll
  `GET .../runs/{id}` until `completed | failed | cancelled`; send `"wait": true` for the
  synchronous 201), `POST .../runs/{id}/cancel` (stop a running run), `GET .../runs`,
  `GET .../runs/{id}`, `GET .../runs/{id}/report`,
  `GET .../runs/{id}/reports/summary`, `GET .../runs/{id}/reports/status-update`
- `POST/GET /assistant/conversations`, `GET/PATCH/DELETE .../{id}`,
  `POST .../{id}/messages` (ask; a failed model/RAG call is stored as a reply with
  `status: failed`), `POST .../{id}/messages/{user_message_id}/retry` (re-answer without
  retyping; idempotent once a reply completed)

Departments live in the database (seeded: `finance`, `revenue_assurance`, `hr`, `bd`,
`compliance`, `audit`). Superadmin can add more; new `rag_enabled` departments get
Knowledge folders + a default RAG agent without new code.

RAG Knowledge for departments with `rag_enabled` (seeded for `hr`, `bd`, `compliance`, `audit`):

- **Search Mode (no LLM):** `POST /knowledge/{department}/search`
- **Ask Mode:** `POST /knowledge/{department}/ask` or `POST /agents/{department}/query`
  (requires `{department}.read`; returns citations from indexed Knowledge).
  Broad inventory questions (“What are the key policies I should know?”, list/show
  policies) use a **catalog** path that returns Knowledge titles (`stop_reason=catalog`)
  instead of relying on chunk retrieval luck.

Index docs (re-run after changing `RAG_EMBEDDER_MODE` or model):

```bash
uv run python scripts/index_rag_knowledge.py
# or: uv run python scripts/index_rag_knowledge.py --department hr
```

Default embeddings are **local Sentence Transformers**
(`RAG_EMBEDDER_MODE=sentence_transformers`). Use `hash` only for offline CI.
Vector backend defaults to Postgres pgvector + FTS (`RAG_VECTOR_BACKEND=postgres` on
`DATABASE_URL`). Use `RAG_VECTOR_BACKEND=memory` for offline unit tests. See
[LOCAL_DOCUMENT_INTELLIGENCE.md](LOCAL_DOCUMENT_INTELLIGENCE.md) and [PHASE4_ADDON.md](PHASE4_ADDON.md).

**Ask first-hit latency:** API boot warms MiniLM (+ CrossEncoder when
`RAG_RERANKER_MODE=cross_encoder`) in a background thread so the first Knowledge Ask
does not pay cold model load. After warmup, empty-hit Ask is mostly embed + DB; with
hits and `ASK_LLM_DEFAULT=ollama`, CPU generation on `qwen2.5:7b` is the remaining
floor. Compose runs **Ollama** (`ollama` + `ollama-init` pull); host Ask uses
`http://127.0.0.1:11434`.

**Knowledge sync:** With `RAG_SCAN_ENABLED=true`, API boot reconciles Postgres
`rag_documents` with each department Knowledge folder (index new/changed, purge
deleted), and a watcher keeps the index updated while the process runs. Manual
`uv run python scripts/index_rag_knowledge.py` remains available for `--force`.

## Auth & live RBAC

- **Thin JWT:** access token carries `sub` + `token_type` + `exp`/`iat` only (60 min).
  Refresh token TTL: 7 days. Permissions are **never** trusted from the token.
- **Live checks:** every protected request loads the user from Postgres (`is_active`,
  `department`, `role_id`) and, when needed, queries `role_permissions` live.
  Revoking a permission or deactivating a user takes effect on the **next** request.
- **Identity provider seam:** `AUTH_PROVIDER_MODE=local` (default). `entra` is a
  `NotImplementedError` stub for a later phase. Downstream deps/agents do not care
  which provider issued identity.
- **Local passwords** exist only for development; PRD §7.1’s “no password store”
  applies once Entra ID is the IdP.

### Bootstrap admin

```bash
uv run python scripts/bootstrap_admin.py
# optional: --force to reset password/role from .env
```

Creates the global **Admin** role (`admin.users.create`, `admin.roles.manage`) and
the first Superadmin user from `BOOTSTRAP_ADMIN_*` env vars (no department).

### Starter roles (seeded by migration)

| Department | Role | Permissions |
|---|---|---|
| finance | User | `finance.read` |
| finance | Manager | read + analyze + generate_reports + send_email |
| revenue_assurance | User / Manager | same pattern |
| hr | User / Manager | `hr.read` (+ `hr.draft_documents` for Manager) |
| bd | User / Manager | `bd.read` (+ `bd.analyze` for Manager) |
| compliance | User / Manager | `compliance.read` (+ `compliance.analyze` for Manager) |
| audit | User / Manager | `audit.read` (+ `audit.analyze` for Manager) |

### Permission templates (admin shortcut)

`POST /auth/admin/roles/{role_id}/apply-template` with `{"template":"finance_fullaccess"}`
expands a **code-defined** bundle into existing catalog keys (same as batch grant).
Templates are not a new permission model and are not admin-creatable.

Bundles: `finance_fullaccess`, `revenue_assurance_fullaccess`, `hr_fullaccess`,
`bd_fullaccess`, `compliance_fullaccess`, `audit_fullaccess`.
Department must match the target role or the request returns `409`.

## RA cashout reconciliation (Phase 3)

Deterministic daily reconciliation of Interpay (master ledger) against the six
active cashout counterparties: Interpush, EP Remit, GHIPSS, TCS, AR
(AirtelTigo), EP Voda-cashout. ACCESS is excluded entirely. **No LLM anywhere
in matching or flagging.**

### How it works

1. Drop per-source exports (`.xlsx`/`.xls`/`.csv`) into `RECON_INCOMING_DIR`
   (`data/reconciliation/incoming`; in Compose: `./data/reconciliation/incoming`).
   Filenames map to sources via `RECON_FILENAME_PATTERNS` (config substrings,
   longest match wins) and the business date is read from the filename
   (`10_08_2026`, `2026-08-10`, `10-08-2026`, `10.08.2026`, `20260805`, or
   Interpay `08_05_2026_to_08_05_2026` month-first ranges) or the file's
   modified date. To recon a folder without the API:

```bash
uv run python scripts/run_recon_folder.py --dir "CASHOUT REPORT FOR 05.08.2026" --date 2026-08-05
```
2. With `RECON_WATCH_ENABLED=true`, a folder watcher scans on startup, watches
   continuously, and polls every `RECON_WATCH_POLL_SECONDS`. A run fires
   automatically once **Interpay is staged** for a date and no file for that
   date changed within `RECON_AUTORUN_SETTLE_SECONDS` — so a **partial folder
   dump** (e.g. missing GHIPSS or Voda) still auto-generates the single report;
   missing counterparties reconcile as 0 transactions.
3. Or trigger manually (RBAC: `revenue_assurance.read` or `.analyze`):

```bash
curl -s -X POST http://localhost:8001/revenue-assurance/reconciliation/run \
  -H "Authorization: Bearer <access_token>" -H "Content-Type: application/json" \
  -d '{"run_date":"2026-08-10"}'
```

   The API answers **202** with the run (`status: queued`); a bounded executor in
   each API worker (`RECON_MAX_CONCURRENT_RUNS`, default 2) picks it up
   (`status: running`) so a burst of clicks never competes with logins and
   listings for request threads. The queue lives in the database, not in the
   worker that answered: any worker with a free slot takes the oldest queued run
   (checked when a run finishes and every `RECON_QUEUE_POLL_SECONDS`), so four
   triggers landing on one worker still use every slot in the API and queued
   runs survive a restart. Poll `GET .../runs/{id}` until the status is
   `completed`, `failed` or `cancelled`. While `RECON_MAX_QUEUED_RUNS` (default
   20) runs are queued or running across the API, `POST .../run` answers **429**
   with `Retry-After`. `POST .../runs/{id}/cancel` cancels a queued run at once
   and stops a running one at its next checkpoint (status `cancelled`, partial
   workbook removed). Running runs heartbeat every couple of seconds; one that
   goes silent for `RECON_RUN_STALE_SECONDS` (worker killed) is marked `failed`
   on startup and whenever runs are listed, read or triggered, so nothing stays
   `running` forever. Add `"wait": true` to block for the old synchronous
   **201** behaviour.

   The SQLAlchemy pool is sized per worker from `DB_POOL_SIZE` /
   `DB_MAX_OVERFLOW` / `DB_POOL_TIMEOUT` (defaults 10 / 20 / 10 s); keep
   `workers × (size + overflow)` under Postgres `max_connections`. When a
   request cannot get a connection within the timeout the API answers **503**
   with `Retry-After: 5` (one warning in the log, no traceback) — a busy
   signal, not a fault.

4. Download the workbooks (RBAC: `revenue_assurance.read` / `analyze`):
   `GET /revenue-assurance/reconciliation/runs/{id}/report` — a
   `CASHOUT_RECON_DD_MM_YYYY_run{id}.xlsx` mirroring the real template with
   **live Excel formulas** (recalculated on open): an **Interpay sheet** with
   the template's 7 XLOOKUP check columns, one sheet per counterparty (source
   columns + live check columns such as `INTERPAY` / `amt in IP` / `DIF` +
   static FLAG + REMARKS), and the **`Reconciliation ` sheet written at the
   template's exact cell coordinates** with the template's own SUMIFS/SUM
   formulas (C5 Interpay total, E8/C9 Interpush, E13/C14 EP Remit, E17/C20
   GHIPSS, E23/E24 TCS, E27/C28 EP Voda, E34 AR, `C39==SUM(C5:C38)`,
   `C40==C39-E39`) and the PREPARED/CHECKED/APPROVED sign-off block at
   B43:E45. Column references are resolved from the sheets actually written —
   if an export ships columns at different positions, the formulas follow
   them; missing sources keep live formulas that evaluate to 0. Documented
   deviations from the template: both interpush check columns use the
   corrected System-Trans-ID join, E24 also counts TCS failed code 100, E38
   stays a static 0 (ACCESS out of scope), and the reverse-check amounts the
   template labeled but never wired go as static values in a clearly-headed
   column G. The run's `totals` JSON carries the engine-computed
   numbers keyed by template cell (`C5`, `E8`, ...).

   Each run generates **exactly one** workbook, chosen with `report_kind`
   (`cashout` default, or `summary` / `status_update`):
   `GET .../runs/{id}/report` (CASHOUT RECON),
   `GET .../runs/{id}/reports/summary` (midnight→generation time), or
   `GET .../runs/{id}/reports/status-update` (full business day). Matching and
   flags always run; Sheet1 carries the same exception pastes on every kind.
   Both Summary and Status-update group the merchant block by Merchant Name;
   Summary pins the OVA cashout block at rows 32–41 and Status-update at 33–42.
   Opening balances on OVA reports are analyst inputs (0). The BP OVA mini-block
   carries the template BLUPAY SUMIFS; the BP sheet stays headers-only until
   BluPay is staged. Rows with a missing timestamp are excluded from OVA source
   tabs and noted in `totals.warnings`.

### Matching rules (verified against the real workbook)

- Join keys per counterparty, each verified two ways (the template's own
  check-column XLOOKUPs + empirical value overlap between the columns): every
  source joins on Interpay **System Trans ID**, except **AR which keys off
  Interpay Ref Number** (`EXT_TXN_NUMBER` ↔ `Interpay Ref Number`).
  **Interpush's key is the export's unnamed column C** (bare id, 298/300 match
  System Trans ID); `External id` (`br209486833`) is a key-derivation fallback
  with the letter prefix stripped. The template's dead `interpush` check
  column joined Interpay Ref Number and matched zero rows — the engine joins
  Interpush on System Trans ID only.
- **Amounts follow the sum-to-zero rule**: counterparty amounts are negative
  (Interpush `Amount`, EP Remit `Amount`, EP Voda `Withdrawn`), Interpay
  `Net To Customer` is positive, and `DIF = amount + amt-in-IP` must be 0.
  GHIPSS's amount column is `Transaction Amount`; AR's is `approved_value`
  (summed for cashin + `TS` rows only, case-insensitive).
- GHIPSS is **presence-only** (never status/amount mismatches); TCS and AR are
  status-only (TCS `0` → success, `100`/`999` → failed; AR `TS`/`TF`);
  Interpush, EP Remit and EP Voda compare status + amount. Date is never a
  comparison field.
- Internal transfers are excluded before matching: Interpush `To name` in
  `RECON_INTERPUSH_INTERNAL_NAMES`; EP Voda `Reason Type` containing
  `RECON_EP_VODA_INTERNAL_REASON_SUBSTRING`.
- Flags: `STATUS_MISMATCH`, `AMOUNT_MISMATCH`, `MISSING_IN_INTERPAY`,
  `MISSING_IN_COUNTERPARTY`, `DUPLICATE`, `CONTROL_TOTAL_MISMATCH` (fires on a
  nonzero C40). Runs and per-flag counts are audit-logged and persisted
  (`reconciliation_runs` / `reconciliation_files`).

### Golden test against the real workbook

`tests/integration/test_golden_real_file.py` splits the real
`CASHOUT RECON 10.08.2026.xlsx` (kept in `tests/fixtures/reconciliation/`,
not committed) into raw per-source exports — stripping the workbook's derived
check columns — and asserts the engine reproduces the template's trustworthy
cached values exactly (C5 = 9,871,756.50 … C39 = E39 = 19,472,444.60,
C40 = 0). It also asserts the generated report's Reconciliation formulas are
byte-identical to the real workbook's own formula texts (documented
corrections excepted). It skips automatically when the workbook is absent.

## Docker Compose

```bash
docker compose -f deployment/docker/docker-compose.local.yml up --build
```

- API: http://localhost:8001
- Postgres: localhost:5432 (`eap` / `eap` / db `eap`)
- Run migrations against Compose Postgres from the host (or exec into a one-off
  container) with `DATABASE_URL=postgresql+psycopg://eap:eap@localhost:5432/eap`

## Claude (mock / live)

`CLAUDE_CLIENT_MODE` defaults to `mock` (Settings default) so unit tests and CI never
call Anthropic. The local Docker stack reads the mode from the repo-root `.env`. To route
Run Ask free-form questions use a **bounded tool-calling agent** (Claude or
Ollama via `llm` / `ask_llm_default`): tools query Layer-1 flags (including
amount filters), scan the generated workbook (customer name, min amount,
identical groups), and search RA policy — so open-ended prompts do not need
new regex branches. Fast “list which flags…” still returns a Layer-1 table
with no model. Explain stays a one-shot policy write-up. To route Ask/Explain
to the real Claude model, set in `.env` (never commit it):

```
CLAUDE_CLIENT_MODE=live
ANTHROPIC_API_KEY=sk-ant-...     # required for live
CLAUDE_MODEL=claude-opus-4-8     # optional, default
CLAUDE_MAX_TOKENS=4096           # optional, default
```

then restart the API container so settings and the cached client reload:

```bash
docker compose -f deployment/docker/docker-compose.local.yml -f frontend/docker/compose.testconsole.yml --env-file .env up -d --force-recreate api
```

Responses report `claude_mocked: false` in live mode. The reconciliation engine uses
no LLM in either mode.

## Lint / test / CI

```bash
./scripts/lint.sh
./scripts/test.sh          # requires local Postgres + migrations
./scripts/local_ci.sh      # sync → lint → migrate → test → compose up
```

GitHub Actions runs lint + Alembic migrate + pytest against a Postgres 16 service.

## When Entra ID lands (not built now)

1. Implement `EntraIdentityProvider`
2. Validate Entra tokens (JWKS)
3. Map Entra identity → existing `users`/`roles`
4. Set `AUTH_PROVIDER_MODE=entra`
5. Restrict or remove local password admin flows

`api/deps.py`, `rbac_service`, and agents should not need redesign — tokens already
carry no permission claims.

## Out of scope (later)

Real Entra SSO, Finance RAG / Finance Deterministic Calculation Engine,
RA Claude explanation-over-flags, tool/workflow enforcement, self-signup/reset/MFA,
per-user permission overrides, Redis permission cache, live embedding providers,
full RAG eval harness, K8s/cloud deploy.
