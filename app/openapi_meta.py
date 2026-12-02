"""OpenAPI title tags and platform description for Swagger UI."""

OPENAPI_DESCRIPTION = """
## Enterprise AI Platform Backend

JWT-protected API for **department knowledge (Search / Ask)**, **Generate**
(finance + RA), department agents, and **Revenue Assurance cashout reconciliation**.

### Authorize
1. `POST /auth/login` with email + password.
2. Click **Authorize** and paste `Bearer <access_token>`
   (or just the token — Swagger adds Bearer).
3. The token user's `department` must match path `{department}` on knowledge/agent/
   generate routes. They also need the matching permission
   (e.g. `hr.read`, `revenue_assurance.generate_reports`).

---

### Frontend actions — Search / Ask / Generate

Documents are the source of truth. RAG (`rag_enabled`) is on for **all** seeded
departments (`finance`, `revenue_assurance`, `hr`, `bd`, `compliance`, `audit`).

| UI button | Endpoint | Notes |
|-----------|----------|------|
| **Search** | `POST /knowledge/{department}/search` | No LLM — passages only |
| **Ask** | `POST /knowledge/{department}/ask` | Retrieve then Claude; **plain text or PDF/DOCX** |
| **Generate** | `POST /departments/{department}/generate` | finance + RA only (RA → Excel) |

**Ask — text or file (Phase 5).** The output format is inferred from the prompt wording.
Default is plain text in `response`. If the user asks for a report/document
(*"write this up as a PDF report"*, *"give me a Word document"*), the grounded answer
is rendered to a narrative **PDF** or **DOCX**: `output_kind` is `pdf`/`docx` and
`artifact.download_url` → `GET /knowledge/{department}/artifacts/download?path=…`
(same bearer token; department-scoped). Refusals never produce a file.

**Generate**
- `revenue_assurance` — runs cashout recon; response includes `report_download_path`
  (e.g. `/revenue-assurance/reconciliation/runs/{id}/report`) for the Excel workbook.
- `finance` — **501** until finance report generation exists.
- Other departments — **404**.

**Revenue Assurance Layer 2 (Phase 5).** After Generate, analysts can call
`POST /revenue-assurance/reconciliation/runs/{id}/explain` (batch write-up of all flags)
or `POST .../runs/{id}/ask` (free-form question). Both retrieve RA policy passages from
the indexed Knowledge folder **before** Claude explains the deterministic flags, cite the
policy filenames, and can return a narrative PDF/DOCX. Claude never re-matches or scores.

**Superadmin** (`department` null) manages users, roles, and departments via
`/auth/admin/*` and cannot call department-scoped agent/Knowledge/Generate routes
as themselves.

**Flow for analysts**
1. Index Knowledge folders (ops): `uv run python scripts/index_rag_knowledge.py`
2. Log in as a user in that department (e.g. HR User).
3. **Search** — find source passages without generation.
4. **Ask** — same retrieval, then Claude answers only from those passages
   (add "as a PDF report" / "as a Word document" to get a file).
5. **Generate** (finance / RA only) — report facade above.
6. **RA only:** `.../runs/{id}/explain` or `.../runs/{id}/ask` for policy-grounded
   explanations of the recon flags.

**Query scope guards (Search / Ask)**
- Off-topic / general knowledge is blocked
  (e.g. HR: *"what time is it in Ohio"*).
- Cross-department intent is blocked
  (e.g. HR: *"what products is BD working on"*).
- **Search** → HTTP **400** with a clear `detail` message.
- **Ask** → HTTP **200** with a refuse message in `response`
  (no Claude call; treat as UI-friendly rejection).

**Sample Search**
- Path: `/knowledge/hr/search`
- Body: `{"query":"How many annual leave days do employees get?","top_k":5}`
- Success: `{ "query": "...", "results": [ { "filename", "content", "score", ... } ] }`

**Sample Ask**
- Path: `/knowledge/hr/ask`
- Body: `{"query":"Summarise our leave policy"}`
- Success: same shape as `/agents/hr/query`
  (`response`, `citations`, `claude_mocked`, …).

**Sample Generate (RA)**
- Path: `/departments/revenue_assurance/generate`
- Body: `{"run_date":"2026-08-10"}` or `{}`
- Success: `run_id`, `status`, `report_available`, `report_download_path`

**Sample Ask (file)**
- Body: `{"query":"Summarise our leave policy as a PDF report"}`
- Success: `output_kind: "pdf"`, `artifact: {filename, content_type, s3_path, download_url}`

**Sample RA ask on a run**
- Path: `/revenue-assurance/reconciliation/runs/42/ask`
- Body: `{"query":"Why are transactions missing in Interpay? Write it up as a Word document."}`
- Success: `response`, `citations[]` (policy filenames), `flag_types[]`,
  `output_kind: "docx"`, `artifact`

Local embeddings default to Sentence Transformers
(`RAG_EMBEDDER_MODE=sentence_transformers`). See `LOCAL_DOCUMENT_INTELLIGENCE.md`.
Claude: `CLAUDE_CLIENT_MODE=mock` (default) or `live` with `ANTHROPIC_API_KEY`.

---

### Two reconciliation paths

- **Ops / folder** — `/revenue-assurance/reconciliation/*` —
  watched incoming folder; trigger or auto-run.
- **Platform / chat (stub)** — `/revenue-assurance/chats/*` —
  upload → mock S3 paths → prompt → recon → artifact URL.

### Platform chat flow (S3 + Claude stubbed)

1. `POST /revenue-assurance/chats` — create a chat session.
2. Upload bytes (`POST .../upload`) or register paths already in mock S3
   (`POST .../files`).
3. `POST .../generate-report` with a natural-language prompt — mock Claude
   acknowledges; backend pulls files by path, runs recon, writes the workbook
   back to mock S3.
4. UI shows the artifact via `download_url` (same idea as Claude/ChatGPT
   file artifacts).

Live AWS S3 and live Anthropic are **out of scope** here; paths look like
`s3://ep-ai-recon/...` but are stored under `MOCK_S3_ROOT` locally.
""".strip()

OPENAPI_TAGS: list[dict[str, str]] = [
    {
        "name": "health",
        "description": (
            "Liveness and readiness probes for load balancers and local smoke checks. "
            '**Sample:** `GET /health` → `{"status":"ok"}`. '
            '`GET /health/ready` → `{"status":"ready"}` '
            "(503 if Postgres is unreachable)."
        ),
    },
    {
        "name": "auth",
        "description": (
            "Login and token refresh. "
            "**Sample input (login):** "
            '`{"email":"admin@example.com","password":"..."}`. '
            "**Sample output:** `access_token`, `refresh_token`, and an informational "
            "`identity` (department, role, permissions — never trust identity alone "
            "for authz)."
        ),
    },
    {
        "name": "admin-users",
        "description": (
            "Provision and update users. Requires `admin.users.create`. "
            "**Sample create:** email, full_name, password (≥8), department_id, role_id. "
            "**Sample output:** `UserOut` with `id`, `is_active`, etc. "
            "Cannot assign the Superadmin role via this API."
        ),
    },
    {
        "name": "admin-departments",
        "description": (
            "Create and update platform departments. Requires `admin.departments.manage`. "
            "Creating a department seeds `{key}.read` / `{key}.write`, starter User/Manager "
            "roles, and Knowledge folders when `rag_enabled` is true. Soft-deactivate via "
            "`is_active=false` (no hard delete)."
        ),
    },
    {
        "name": "admin-rbac",
        "description": (
            "Roles, permission catalog, grants, and department templates. "
            "Requires `admin.roles.manage`. Permission catalog is migration-seeded "
            "(list + grant to roles only; no permission CRUD). "
            '**Sample grant:** `{"permission_keys":["revenue_assurance.read"]}`. '
            '**Sample template:** `{"template":"revenue_assurance_fullaccess"}`.'
        ),
    },
    {
        "name": "knowledge",
        "description": (
            "**Document intelligence (Search / Ask for every rag_enabled department).** "
            "Wire UI **Search** → `POST /knowledge/{department}/search` (no LLM; passages). "
            "Wire UI **Ask** → `POST /knowledge/{department}/ask` (RAG retrieve then Claude). "
            "Ask returns plain text by default, or a narrative **PDF/DOCX** artifact when the "
            "prompt asks for a report/document (`output_kind`, `artifact.download_url` → "
            "`GET /knowledge/{department}/artifacts/download`). "
            "All seeded departments have `rag_enabled`. "
            "Requires matching JWT department + `{department}.read`. "
            "Off-topic / cross-dept queries: Search → 400; Ask → refuse text without Claude. "
            "Embeddings: local Sentence Transformers by default (not OpenAI)."
        ),
    },
    {
        "name": "departments",
        "description": (
            "**Generate button (finance + Revenue Assurance only).** "
            "`POST /departments/{department}/generate` — "
            "`revenue_assurance` runs recon and returns `report_download_path`; "
            "`finance` returns **501** Not Implemented; other departments **404**. "
            "Requires matching JWT department + `{department}.generate_reports`."
        ),
    },
    {
        "name": "agents",
        "description": (
            "Department agents (`POST /agents/{department}/query`). "
            "Prefer `/knowledge/{department}/ask` for document-grounded Ask in the UI. "
            "Caller must match `{department}` and hold `{department}.read`. "
            "Finance/RA agents remain specialized; Knowledge Ask uses RAG for all depts. "
            '**Sample input:** `{"query":"What is the leave policy?"}`.'
        ),
    },
    {
        "name": "revenue-assurance",
        "description": (
            "Ops reconciliation against the staged incoming folder. "
            "`POST /run` with optional `run_date` and `report_kind` "
            "(`cashout` | `summary` | `status_update` — exactly one workbook). "
            "Matching/flags always run; Sheet1 has the same exception pastes. "
            "Download via `GET /runs/{id}/report`, `.../reports/summary`, or "
            "`.../reports/status-update`. BP/BluPay cells are blank on OVA reports. "
            "(all with `revenue_assurance.read` or `analyze`). "
            "**Layer 2 (Phase 5):** `POST /runs/{id}/explain` and `POST /runs/{id}/ask` — "
            "RA policy passages are retrieved from Knowledge before Claude explains the "
            "deterministic flags; plain text or narrative PDF/DOCX. "
            '**Sample run input:** `{"run_date":"2026-08-10"}`. '
            "**Sample run output:** `status`, `flags_summary`, "
            "`totals.reconciliation`, `files[]`."
        ),
    },
    {
        "name": "recon-chat",
        "description": (
            "Stub platform flow: chat session + mock S3 paths + generate-report "
            "artifact. For frontend parallel work while live S3/Claude are pending. "
            "**Flow sample:** create chat → upload Interpay/OVA files → "
            '`{"prompt":"Generate cashout recon","run_date":"2026-08-10"}` → '
            "receive `artifact.s3_path` + `download_url` + mock assistant message."
        ),
    },
]
