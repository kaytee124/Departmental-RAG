"""OpenAPI title tags and platform description for Swagger UI."""

OPENAPI_DESCRIPTION = """
## Enterprise AI Platform Backend

JWT-protected API for **department knowledge (Search / Ask)**, department agents,
and **Revenue Assurance cashout reconciliation**.

### Authorize
1. `POST /auth/login` with email + password.
2. Click **Authorize** and paste `Bearer <access_token>`
   (or just the token — Swagger adds Bearer).
3. The token user's `department` must match path `{department}` on knowledge/agent routes.
   They also need `{department}.read` (e.g. `hr.read`).

---

### Knowledge — Search vs Ask (frontend buttons)

Documents are the source of truth. The LLM is optional.

| UI button | Endpoint | LLM? |
|-----------|----------|------|
| **Search** | `POST /knowledge/{department}/search` | No — passages only |
| **Ask** | `POST /knowledge/{department}/ask` | Optional Claude |

**Departments:** stored in the database (Superadmin can add more). Knowledge Search/Ask
requires `rag_enabled` on that department (seeded for `hr`, `bd`, `compliance`, `audit`).
Finance / RA agents remain available; their Knowledge RAG flag is off until enabled.

**Superadmin** (`department` null) manages users, roles, and departments via
`/auth/admin/*` and cannot call department-scoped agent/Knowledge routes as themselves.

**Flow for analysts**
1. Index Knowledge folders (ops): `uv run python scripts/index_rag_knowledge.py`
2. Log in as a user in that department (e.g. HR User).
3. **Search** — find source passages without generation.
4. **Ask** — same retrieval, then Claude answers only from those passages.

**Query scope guards (both modes)**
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

Local embeddings default to Sentence Transformers
(`RAG_EMBEDDER_MODE=sentence_transformers`). See `LOCAL_DOCUMENT_INTELLIGENCE.md`.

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
            "**Document intelligence (primary Search / Ask APIs for the frontend).** "
            "Wire UI **Search** → `POST /knowledge/{department}/search` (no LLM; passages). "
            "Wire UI **Ask** → `POST /knowledge/{department}/ask` (retrieve then Claude). "
            "Path `{department}` must be an active DB department with `rag_enabled`. "
            "Requires matching JWT department + `{department}.read`. "
            "Off-topic / cross-dept queries: Search → 400; Ask → refuse text without Claude. "
            "Embeddings: local Sentence Transformers by default (not OpenAI)."
        ),
    },
    {
        "name": "agents",
        "description": (
            "Ask Mode via department agents (same grounding as `/knowledge/.../ask`). "
            "Prefer `/knowledge/{department}/ask` for new UI work. "
            "Caller must match `{department}` and hold `{department}.read`. "
            "HR/BD/Compliance/Audit synthesize from retrieved Knowledge. "
            '**Sample input:** `{"query":"What is the leave policy?"}`.'
        ),
    },
    {
        "name": "revenue-assurance",
        "description": (
            "Ops reconciliation against the staged incoming folder. "
            "`POST /run` with optional `run_date`; list/get runs; download `.xlsx` with "
            "`revenue_assurance.generate_reports`. "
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
