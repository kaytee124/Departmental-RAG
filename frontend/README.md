# Emergent AI — local frontend (staff portal + test console)

A throwaway Vite + React frontend for running the platform **entirely on your machine**.
It lives in `frontend/`; deleting this folder has no effect on the backend, tests, Compose,
or CI. Nothing under `app/` is modified — the local stack is configured purely through a
Compose override and environment variables.

Two apps share one login and one dev server:

| URL | Purpose |
|---|---|
| `http://localhost:3000/` | **Emergent AI staff portal** — what company staff would use. Branded, routed, no developer hints. Suitable for demoing to non-technical colleagues. |
| `http://localhost:3000/console` | **Developer test console** — exercises every backend endpoint with raw status + JSON. Not linked from the portal; type the URL. |

### Portal routes

| Route | Who | What |
|---|---|---|
| `/login` | everyone | Sign-in page with a discreet "Use a demo account" list |
| `/` | everyone | Home: greeting, quick actions, recent conversations and reports; RA sees the latest run; the administrator sees counts + admin shortcuts |
| `/assistant`, `/assistant/:id` | department staff | Chat grounded in the department's documents; "… as a PDF/Word document" produces a downloadable file. Deep links: `?ask=…`, `?run=<id>` (discuss a reconciliation run), `?doc=<file>` (ask about a library document) |
| `/library`, `/library/:doc` | department staff | Knowledge library: the documents the assistant answers from, with a reader and passage search |
| `/reports` | department staff | Every PDF/Word/Excel file generated in this browser, re-downloadable |
| `/reconciliation`, `/reconciliation/runs/:id` | Revenue Assurance | Upload exports → run → runs table; run detail with flags, source files, workbook download, Explain (text/PDF/Word) and "Discuss in Assistant" |
| `/admin/users`, `/admin/departments`, `/admin/roles` | administrator | Staff accounts, departments, role permissions — in plain language |

Routes are guarded: signed-out users go to `/login`; department pages redirect the
administrator home; RA and admin pages redirect everyone else home.

### Live Claude (Opus 4.8) vs mock

The Claude mode is read from the repo-root `.env` (the compose override no longer forces
mock). To answer with the real model, put these in `.env` (never commit it):

```
CLAUDE_CLIENT_MODE=live
ANTHROPIC_API_KEY=sk-ant-...     # required for live; never commit a real key
CLAUDE_MODEL=claude-opus-4-8     # optional, this is the default
CLAUDE_MAX_TOKENS=4096           # optional, this is the default
```

then restart the API so settings and the cached Claude client reload:

```powershell
docker compose -f deployment/docker/docker-compose.local.yml -f frontend/docker/compose.testconsole.yml --env-file .env up -d --force-recreate api
```

In live mode Ask/Explain responses carry `claude_mocked: false` and the answer text comes
from Opus 4.8 (grounded in the retrieved passages, with citations). If the key is missing
the API fails on the first Ask with a configuration error rather than silently falling back.

With `CLAUDE_CLIENT_MODE=mock` (the default for tests/CI, and the fallback when the var is
unset) the portal does not show the placeholder model text. Instead an answer reads "Based
on your department's policies:" followed by the retrieved passages (the real citations), and
PDF/Word requests still produce real files. Nothing in the portal mentions mocks, models or
endpoints.

## One-command bring-up (Docker)

Prerequisites: Docker Desktop, Node 18+, a repo-root `.env` (copy `.env.example`).

```powershell
# from the repo root
powershell -ExecutionPolicy Bypass -File frontend/docker/up.ps1

cd frontend
npm install
npm run dev        # http://localhost:3000
```

`up.ps1` starts Docker Desktop if needed, builds and starts **postgres (pgvector) + Ollama + api**
with the test-console override, then runs Alembic migrations, bootstraps the Superadmin,
indexes the RAG Knowledge folders and seeds the demo users. Flags: `-NoBuild` (reuse
image), `-SkipIndex`.

The first build is slow: the backend image installs `sentence-transformers`/torch, and the
first RAG indexing downloads the MiniLM embedding model (cached in `frontend/.cache/`).

```powershell
powershell -ExecutionPolicy Bypass -File frontend/docker/down.ps1                # stop
powershell -ExecutionPolicy Bypass -File frontend/docker/down.ps1 -Reset         # + drop DB volume
powershell -ExecutionPolicy Bypass -File frontend/docker/down.ps1 -PurgeUploads  # + clear uploads
```

### What the override changes (`frontend/docker/compose.testconsole.yml`)

| Setting | Value | Why |
|---|---|---|
| `CLAUDE_CLIENT_MODE` | `${CLAUDE_CLIENT_MODE:-mock}` | Read from the repo `.env`. `live` calls Anthropic (needs `ANTHROPIC_API_KEY`; model `CLAUDE_MODEL`, default `claude-opus-4-8`). `mock` returns a deterministic answer (model `claude-mock-phase1`) while still producing real citations and PDF/DOCX artifacts |
| `RECON_WATCH_ENABLED` | `false` | Runs are triggered from the UI |
| `MOCK_S3_ROOT` | `/app/data/mock_s3` | File-backed S3 stand-in |
| `HF_HOME` | `/app/.cache/huggingface` | Persist the embedding model |
| bind mounts | `frontend/uploads/*`, `frontend/.cache`, `scripts/` | See below |

In mock mode no external service is called except the one-time Hugging Face model download;
in live mode Ask/Explain also calls the Anthropic API.

## Local "S3": `frontend/uploads/`

| Folder | Mounted at | Contents |
|---|---|---|
| `uploads/recon_incoming` | `RECON_INCOMING_DIR` | Source exports for reconciliation, one `DD.MM.YYYY/` batch folder per business date |
| `uploads/recon_output` | `RECON_OUTPUT_DIR` | Excel workbooks produced by runs |
| `uploads/mock_s3` | `MOCK_S3_ROOT` | Ask/Explain PDF-DOCX artifacts, recon-chat uploads |

Browsers can't write to disk, so the Vite dev server exposes a tiny storage API
(`/__console/files`, `/__console/upload`, `/__console/files` DELETE — see
`vite-plugins/consoleStorage.js`). The **Storage** tab in the console, the drop-zones on
Generate/Recon, and the portal's Reconciliation page all use it. Dropping
`Interpay 10_08_2026.xlsx` there makes it immediately visible to the API container.

### Recon batch folders

Counterparty exports are timestamped when they are generated (often after midnight), so
dating each file from its own name splits one day's set across two dates — e.g.
`Voda_20261105220321.xlsx` vs `Interpay 11_05_2026_to_11_05_2026.xlsx`. The backend
therefore treats **one subfolder of `recon_incoming` as one business date**:

```
uploads/recon_incoming/
  06.11.2026/            <- folder name wins as the business date
    Interpay 11_05_2026_to_11_05_2026.xlsx
    GHIPPSS20261105_200253.xlsx
    Voda_20261105220321.xlsx ...
  some_batch/            <- no date in the name: the Interpay file's date is used
  tcs_10_08_2026.xlsx    <- loose files are still dated individually (legacy)
```

The portal's Reconciliation page builds these folders for you: drop a folder (or files),
confirm the pre-filled business date (folder name → Interpay date → pick one), and
"Stage" uploads to `recon_incoming/<DD.MM.YYYY>/` via `/__console/upload?name=<batch>/<file>`.
Runs are always sent with an explicit `run_date` so a stray file can never change which
batch is reconciled. `DELETE /__console/files?name=<batch>` removes a whole batch.

The same plugin serves the department Knowledge folders read-only
(`/__console/knowledge?dept=`, `/__console/knowledge/file?dept=&name=`, rooted at
`data/company_documents/<dept>/Knowledge`) for the portal's Knowledge library. Add or edit
a `.md` there and re-run the indexer to make the assistant aware of it:

```powershell
docker compose --env-file .env -f deployment/docker/docker-compose.local.yml -f frontend/docker/compose.testconsole.yml exec -T api python scripts/index_rag_knowledge.py
```

Filenames map to sources by substring (`interpay`, `interpush`, `ep_remit`, `ghipss`, `tcs`,
`airteltigo`, `voda`) and the business date is parsed from the name. A run needs at least
the Interpay file.

## Logins

| User | Password | Notes |
|---|---|---|
| `admin@example.com` | `ChangeMeAdmin123!` | Superadmin (from `BOOTSTRAP_ADMIN_*`) — admin pages only; no department, so no chat |
| `hr.user@example.com` | `Password123!` | HR / User |
| `fin.manager@example.com`, `fin.user@example.com` | `Password123!` | Finance Manager / User |
| `ra.manager@example.com`, `ra.user@example.com` | `Password123!` | Revenue Assurance Manager / User (Manager can download workbooks) |
| `bd.user`, `compliance.user`, `audit.user` `@example.com` | `Password123!` | other departments |

Demo users are created by `up.ps1` (`tools/seed-demo-users.mjs`) or the "Seed demo users"
button on the console's Health & tools tab. The list lives in `src/demoUsers.js`.

## Suggested demo script

1. **HR user** → Home → *Ask the assistant* → "How many days of annual leave do I get? Give
   me the answer as a PDF report" → PDF card appears → *My reports* shows it → *Knowledge
   library* → open *Leave Policy* → *Ask the assistant about this document*.
2. **RA manager** → *Reconciliation* → drop a day's export folder (e.g. `06.11.2026/`) →
   confirm the business date → *Stage* → *Run reconciliation* → open the run → flags, source files,
   choose workbook (*Cashout recon* / *Summary (as-of)* / *Status update*), *Download*, *Explain all flags* as PDF → *Discuss in Assistant* → ask a
   follow-up → *My reports* lists the PDF and the workbook.
3. **Platform administrator** → Home counts → *Users*: add a colleague to Compliance →
   *Roles & access*: add or remove a permission with the +/× chips → *Departments*: create one.
4. Append `/console` to the URL to show the developer view of the same backend.

Assistant conversations live on the backend (`/assistant/conversations`): the sidebar,
Home's "Recent conversations" and every question/answer go through those endpoints, and a
reply that failed (model, RAG or network) shows **Retry**, which calls
`POST /assistant/conversations/{id}/messages/{user_message_id}/retry` so nothing has to be
retyped. Reconciliation runs are started asynchronously (`POST .../run` → 202, status
`queued` until a run slot is free, then `running`) and polled; **Stop** / **Cancel run**
call `POST .../runs/{id}/cancel`, and a full queue (429) is reported in the run banner.
Only the reports list is still per user in `localStorage`.

## Test console pages

| Tab | Endpoints |
|---|---|
| Health & tools | `GET /health`, `GET /health/ready`, `POST /auth/refresh`, seed demo users, raw request tool |
| Storage | dev-server upload folders (not backend endpoints) |
| Admin · Users | `POST /auth/admin/users`, `PATCH /auth/admin/users/{id}` |
| Admin · Departments | `GET/POST /auth/admin/departments`, `PATCH .../{id}` |
| Admin · RBAC | roles list/create, permissions, grant, revoke, apply-template |
| Knowledge | `POST /knowledge/{d}/search`, `POST /knowledge/{d}/ask`, artifact download |
| Agents | `POST /agents/{d}/query`, `POST /agents/{d}/actions/send_email` |
| Generate | `POST /departments/{d}/generate` (+ Excel download for RA) |
| Recon | run (202 + polling), cancel, runs, run detail, workbook download, `explain`, `ask` on a run |
| Assistant (portal) | `/assistant/conversations` CRUD, `.../messages`, `.../messages/{id}/retry` |
| Recon chat | create chat, upload, register files, generate-report, artifact, download |

Every console page shows the HTTP status and raw JSON of the last response.

## Running the backend without Docker

```bash
uv run uvicorn app.main:app --reload --port 8001
```

Set `VITE_API_BASE_URL` in `frontend/.env` if the API is not on `http://localhost:8001`.
Port 3000 is already in the backend's default `CORS_ORIGINS`.
