# CURSOR PROJECT 1 — Enterprise AI Platform: Phase 1 (Foundation & Architecture)

> **Source of truth:** `PRD_Enterprise_AI_Platform.pdf` (Draft v1.0, 28 July 2026).
> This document is a build brief derived from that PRD, specifically Section 23 ("Development
> Roadmap", Phase 1) and Section 19 ("Project & Folder Structure"). If anything in this file
> conflicts with the PRD, the PRD wins — flag the conflict and ask before proceeding.

---

## 0. Read This First (Rules of Engagement for Cursor)

1. **Ask before assuming.** If a requirement is ambiguous, missing, or not covered by this
   document or the PRD, **stop and ask a clarifying question**. Do not invent business logic,
   permission rules, department names, or API contracts. A wrong assumption compounds across
   every later phase — this platform is explicitly designed to avoid rearchitecture (PRD §5,
   "Extensibility without redesign"), and that starts with getting Phase 1 right.
2. **Backend-only repo.** This repo is the **FastAPI backend only**. The React/Next.js frontend
   (PRD §18, §19) is built and hosted **separately** and is out of scope here. Do not scaffold a
   `frontend/` directory, do not add Node.js, npm, or any JavaScript tooling to this repo. The
   only frontend-related work in this repo is exposing a clean, documented API surface (CORS
   config, OpenAPI schema) that a separately-hosted frontend can consume later.
3. **Python + FastAPI only.** No Node.js anywhere in this repo — not for tooling, not for
   scripts, not for CI. If a task seems to need a Node-based tool (e.g. a linter, a doc
   generator), find or ask for a Python-native alternative instead.
4. **Everything runs local-first.** No cloud deployment, no cloud CI/CD runners, no managed
   Kubernetes, no cloud registries in Phase 1. All CI/CD steps (lint → test → build → run) must
   target the developer's local Docker Engine / Docker Compose setup. See Section 5 below.
5. **No live Claude API calls in Phase 1.** The Anthropic API key does not exist yet — real
   integration is Phase 3 of the roadmap (Fraud Detection ML Model phase follows; Claude wiring
   begins earlier but with real credentials from Phase 4 onward per the roadmap, and this
   project's own instruction is explicit: **treat Phase 3 as when real Claude wiring happens**).
   For Phase 1, the Claude client must be a **stubbed/mocked client** that returns a fixed,
   realistic, assumed response shaped like a real Anthropic SDK `Message` response. Tests assert
   against that assumed response — they must never attempt a live network call.
6. **Every recommendation must trace back to the PRD.** Where this document makes an
   architectural choice (e.g. folder names, a specific package), it is derived from PRD §18–20.
   Where a choice is *not* specified by the PRD, it is called out explicitly in Section 9
   ("Open Questions — Ask Before Building") and Cursor must not silently pick one.

---

## 1. Phase 1 Definition (per PRD §23, Roadmap Table)

| Field | PRD Text |
|---|---|
| **Phase** | 1. Foundation Architecture |
| **Objective** | Stand up core services, CI/CD, environments |
| **Key Deliverables** | Repo structure, base API skeleton, deployment pipeline |
| **Success Criteria** | A "hello world" agent request round-trips through **router → stub agent → Claude** in dev. |

Everything in this document exists to satisfy that one success criterion, safely and in a way
that doesn't have to be undone in Phase 2 (Auth & Permissions) or Phase 3.

### 1.1 Explicitly Out of Scope for Phase 1

Do not build these now, even partially — they belong to later phases and pulling them forward
risks locking in premature decisions:

- SSO / OAuth2 / JWT authentication and RBAC (Phase 2, PRD §7)
- Real permission enforcement, RAG retrieval, vector database, document indexing (Phase 3, PRD §11)
- Finance deterministic calculation engine (Phase 4, PRD §8)
- Reconciliation engine (Phase 5, PRD §9.1)
- Fraud detection ML model / scoring service (Phase 6, PRD §9.2, §14)
- HR RAG knowledge base (Phase 7, PRD §10)
- Any tool execution (email, notifications, report generation) (PRD §12)
- Workflow orchestration (PRD §13)
- Real Claude API credentials or live calls (Phase 3+ per this project's explicit instruction)
- Kubernetes manifests, cloud provider config, managed database provisioning

If Cursor finds itself building any of the above "just to make the demo nicer," stop — that's a
sign the scope is drifting and it needs to ask first.

---

## 2. High-Level Flow to Prove in Phase 1

```mermaid
flowchart LR
    Client[Dev client / curl / Swagger UI] -->|POST /agents/finance/query| Router[Department Router]
    Router -->|department = finance| StubAgent[Finance Stub Agent]
    Router -->|department = revenue_assurance| StubAgent2[Revenue Assurance Stub Agent]
    Router -->|department = hr| StubAgent3[HR Stub Agent]
    StubAgent --> ClaudeClient[Claude Client\n(MOCKED in Phase 1)]
    ClaudeClient -->|assumed fixed response| StubAgent
    StubAgent -->|structured response + citations placeholder| Router
    Router --> Client
```

This mirrors PRD §6 (Component Overview) at minimum scale: **Router → Department Agent → Claude
(Anthropic API)**, with Authentication, RAG Substrate, Deterministic Engines, and Audit Logging
stubbed out or deferred, never skipped conceptually — the seams for them must exist even if the
implementation is a no-op today.

---

## 3. Repository Structure (Backend-Only, Adapted from PRD §19)

The PRD's full-platform structure includes `frontend/`. Since this repo is backend-only, that
directory is **omitted here** and lives in a separate repository. Everything else is adapted
directly from PRD §19, scoped to what Phase 1 actually needs, with clearly marked placeholders
for what Phases 2+ will fill in.

```
enterprise-ai-platform-backend/
├── app/
│   ├── main.py                     # FastAPI app factory, startup/shutdown, router mounting
│   ├── core/
│   │   ├── config.py                # Pydantic Settings — env-driven config, incl. MOCK_CLAUDE flag
│   │   ├── logging.py               # Structured logging setup (JSON logs, request-id middleware)
│   │   └── constants.py             # Department enum, risk tiers, etc. (only what Phase 1 needs)
│   ├── api/
│   │   ├── deps.py                  # Shared FastAPI dependencies (Phase 1: minimal/no-op)
│   │   └── v1/
│   │       ├── router.py            # Top-level API router, mounts department + health routes
│   │       ├── health.py            # GET /health, GET /health/ready
│   │       └── agents.py            # POST /agents/{department}/query (PRD §20)
│   ├── agents/
│   │   ├── base.py                  # Abstract "Agent" interface (system prompt, name, stub logic)
│   │   ├── router.py                # Department Router: validates department key, dispatches
│   │   ├── finance/
│   │   │   └── agent.py             # Stub Finance agent (Phase 1: hello-world only)
│   │   ├── revenue_assurance/
│   │   │   └── agent.py             # Stub Revenue Assurance agent
│   │   └── hr/
│   │       └── agent.py             # Stub HR agent
│   ├── integrations/
│   │   └── claude/
│   │       ├── client.py            # ClaudeClient interface + MockClaudeClient (Phase 1 impl)
│   │       └── schemas.py           # Request/response models mirroring Anthropic Messages API
│   ├── schemas/
│   │   └── agent.py                 # Pydantic request/response models for /agents/*/query
│   └── shared/
│       └── exceptions.py            # Domain exceptions (e.g. UnknownDepartmentError)
├── tests/
│   ├── unit/
│   │   ├── test_agents_router.py
│   │   └── test_mock_claude_client.py
│   └── integration/
│       └── test_agents_query_endpoint.py
├── deployment/
│   └── docker/
│       ├── Dockerfile
│       └── docker-compose.local.yml
├── scripts/
│   ├── lint.sh
│   ├── test.sh
│   └── local_ci.sh                  # Runs lint → test → build → compose up, in order
├── .env.example
├── pyproject.toml                   # Or requirements.txt — SEE OPEN QUESTIONS (Section 9)
├── .pre-commit-config.yaml
├── .github/
│   └── workflows/
│       └── ci.yml                   # Lint + test only — no deploy step (see Section 5)
└── README.md
```

**Notes:**
- `database/` and `rag/` and `ml/` and `workflows/` directories from the PRD's full structure
  (§19) are **not created yet**. Creating empty placeholder folders for future phases is
  acceptable **only if the user confirms they want that now** — otherwise it invites drift
  between "structure that exists" and "structure that's implemented." Ask first (Section 9).
- `agents/base.py` must define the agent interface in a way that Phase 4/7 real agents
  (Finance calc engine, HR RAG) can implement without changing the router or the API layer —
  this is the "extensibility without redesign" principle (PRD §5) applied from day one.

---

## 4. Component-by-Component Build Instructions

### 4.1 FastAPI App Skeleton
- `app/main.py` creates the FastAPI app, mounts `api/v1/router.py`, wires up structured logging
  middleware, and configures CORS with an explicit, config-driven allow-list of origins (the
  separately-hosted frontend's dev URL — ask what that is, don't guess `localhost:3000` without
  confirming).
- Expose `/health` (liveness) and `/health/ready` (readiness) per standard practice — the PRD
  doesn't specify these explicitly, but they're required to prove "deployment pipeline" works
  per the Phase 1 success criteria, and Kubernetes/orchestrators will need them later.

### 4.2 Department Router (PRD §6, §20)
- Implements the **Department Router** responsibility from PRD §6.1: "reads [context] and
  directs the request to the correct department agent."
- In Phase 1, there is **no session token and no permission check yet** (that's Phase 2) — the
  router simply validates that `{department}` in the URL path is one of the three known values
  (`finance`, `revenue_assurance`, `hr`) and dispatches to the matching stub agent. An unknown
  department returns `404` with a clear error, not a silent fallback.
- Structure the router so that adding a department in a later phase means adding a new agent
  module and registering it — not modifying router internals (PRD §5, "Extensibility without
  redesign", proven early per §24's Phase 8 test).

### 4.3 Stub Department Agents (PRD §6.1, §8–10)
- Each of `finance/agent.py`, `revenue_assurance/agent.py`, `hr/agent.py` implements the shared
  `Agent` interface from `agents/base.py`.
- Phase 1 behavior: assemble a minimal context object (department name, the user's query string
  — no RAG, no tools, no deterministic engine), call the Claude client, and return its response
  wrapped in the API's response schema. This mirrors PRD §6.1's description of the Department
  Agent role ("Holds department-specific system prompt... Assembles context before calling
  Claude") at the smallest possible scale.
- Each stub agent should carry a **placeholder system prompt** distinct per department (e.g.
  "You are the Finance Agent for [Company]. (Phase 1 stub — real prompt defined in Phase 4.)")
  so the seam for real prompts is visible and department-specific from the start.

### 4.4 Claude Client — Mocked (Explicit Phase 1 Requirement)
- `integrations/claude/client.py` defines an abstract `ClaudeClient` interface with a single
  method, e.g. `generate(system_prompt: str, user_message: str) -> ClaudeResponse`.
- Implement `MockClaudeClient`, which returns a **fixed, assumed response** — do not call
  `api.anthropic.com` or import the real Anthropic SDK's network path in Phase 1. The mock
  response object should still be shaped like a real Anthropic Messages API response (see PRD's
  own API conventions and the product's Messages API) so that swapping in the real client in
  Phase 3 is a drop-in replacement, not a rewrite of every caller.
- Wire the client selection through `core/config.py` via a setting such as
  `CLAUDE_CLIENT_MODE: Literal["mock", "live"] = "mock"`, defaulting to `"mock"`. Do **not** add
  a real `live` implementation in Phase 1 — leave a `NotImplementedError` placeholder with a
  `# TODO(Phase 3): implement live Anthropic client` comment, so the seam is explicit but no
  dead/untested network code ships early.
- Never accept or store an `ANTHROPIC_API_KEY` value beyond an unused placeholder in
  `.env.example` — there is nothing to authenticate yet in Phase 1.

### 4.5 API Endpoint (PRD §20)
- Implement exactly the endpoint the PRD specifies as relevant to this phase:
  `POST /agents/{department}/query` — "Submit a user question to a department agent; returns a
  Claude-generated response with citations."
- Phase 1 response includes a `citations` field in the schema **even though it will always be
  empty/placeholder** in Phase 1 — this keeps the response contract stable for the frontend team
  building against this API now, rather than introducing a breaking schema change in Phase 3.
- Do not implement any other endpoint from PRD §20's table yet (`/auth/*`, `/tools/*`,
  `/ml/*`, `/rag/*`, `/notifications/*`, `/reports/*`, `/audit/*`) — they belong to later phases.

### 4.6 Logging (PRD §5, "Full auditability" — binding from day one)
- PRD §5 states auditability is a **binding principle on every component**, not a Phase 2+
  feature. Phase 1 must include structured (JSON) request logging — caller info is unavailable
  pre-auth, so log what exists: timestamp, department, request id, latency, and whether the
  Claude call was mocked. This is not the full Audit & Logging Service (PRD §16) — it is the
  minimum seam so Phase 2+ can extend it into the real audit trail without retrofitting logging
  into code that didn't have any.

---

## 5. Local-First CI/CD (No Cloud Targets Yet)

The user's explicit instruction: **all CI/CD feeds into the local Docker system** until the
project is ready for live testing hosting. Concretely:

1. **`deployment/docker/Dockerfile`** — multi-stage build, Python slim base image, installs
   dependencies, runs the FastAPI app via `uvicorn` (or `gunicorn` + `uvicorn` workers — ask,
   see Section 9).
2. **`deployment/docker/docker-compose.local.yml`** — brings up the backend service. Ask
   whether to include a PostgreSQL container now (unused until Phase 2 but scaffolding it early
   is common) or defer it entirely until Phase 2 actually needs a database — don't add unused
   infrastructure without confirming (see Section 9).
3. **`scripts/local_ci.sh`** — a single script that runs, in order: dependency install →
   lint → unit tests → integration tests → `docker build` → `docker compose up`. This *is* the
   "deployment pipeline" deliverable for Phase 1 — it's just a local pipeline, not a cloud one.
4. **`.github/workflows/ci.yml`** — if the user wants GitHub Actions wired up even while hosting
   locally, this workflow should run lint + test only, on every push/PR. It must **not** attempt
   to build/push to a container registry or deploy anywhere — there is nowhere to deploy to yet.
   Confirm with the user whether they want this file at all in Phase 1 (Section 9).

---

## 6. Testing Requirements (PRD Success Criteria Made Concrete)

- **Unit tests**: department router correctly dispatches to each of the three stub agents and
  correctly rejects an unknown department; `MockClaudeClient` returns the assumed fixed
  response and never attempts network I/O (assert via a network-blocking fixture or by not
  importing any HTTP client in the mock path).
- **Integration test**: `POST /agents/finance/query` (and the other two departments) round-trips
  end-to-end through the real FastAPI app (via `TestClient`/`httpx.AsyncClient`) and asserts the
  response contains the assumed mocked Claude content — this is the automated proof of the
  Phase 1 success criterion ("hello world agent request round-trips through router → stub agent
  → Claude in dev").
- Tests must never require Docker, a database, or network access to run — Phase 1 has none of
  those as hard dependencies for the code path being tested.

---

## 7. Definition of Done for Phase 1

Phase 1 is complete when **all** of the following are true:

- [ ] Repo scaffolded per Section 3, backend-only, no Node/frontend tooling present.
- [ ] `docker compose -f deployment/docker/docker-compose.local.yml up` starts the API locally.
- [ ] `GET /health` returns `200` from the running container.
- [ ] `POST /agents/finance/query`, `.../revenue_assurance/query`, `.../hr/query` each return a
      `200` with the mocked Claude response, proving router → stub agent → Claude (mocked).
- [ ] An unknown department (e.g. `.../procurement/query`) returns a clean `404`, not a 500.
- [ ] Unit + integration tests pass locally via `scripts/test.sh` with no network or DB required.
- [ ] `scripts/local_ci.sh` runs the full local pipeline (lint → test → build → up) successfully.
- [ ] No `ANTHROPIC_API_KEY` is required to run anything in this phase.
- [ ] README documents how to run locally, how the mock Claude client works, and explicitly
      states that live Claude integration is deferred to Phase 3.

---

## 8. Explicit Instruction to Cursor: When to Stop and Ask

Cursor must pause and ask the user (not guess) whenever it hits any of the following, and should
treat this list as illustrative, not exhaustive — the underlying rule is: **if two reasonable
engineers could implement this differently, ask which one the user wants**:

- Any naming choice not fixed by the PRD (package manager, dependency versions, exact env var
  names beyond what's implied here).
- Whether to scaffold empty placeholder directories for Phase 2+ subsystems (`database/`,
  `rag/`, `ml/`, `workflows/`) now or only when those phases begin.
- Whether GitHub Actions CI should exist at all in Phase 1, given everything is local-first.
- Whether to include a database container in `docker-compose.local.yml` in Phase 1 even though
  nothing uses it yet.
- The exact shape of the mocked Claude response (what "assumed response" text/content to use).
- The frontend's dev origin for CORS configuration.
- Python version, ASGI server choice (uvicorn alone vs. gunicorn+uvicorn workers), and
  dependency/package management tool (pip + requirements.txt vs. Poetry vs. uv).
- Whether pre-commit hooks and/or a linter/formatter stack should be installed now or later.
- Anything touching authentication, permissions, or real credentials — these are categorically
  out of scope for Phase 1 and any request to add them should be redirected back to this
  document's Section 1.1, with a note that it belongs in Phase 2 or 3.

---

## 9. Open Questions — Ask Before Building

Cursor should ask the user these questions **before** writing code, batched sensibly rather than
one at a time where possible:

1. Package manager: `pip` + `requirements.txt`, `Poetry`, or `uv`?
2. Python version to target (e.g. 3.11, 3.12)?
3. Should `docker-compose.local.yml` include a PostgreSQL container now, or defer until Phase 2
   actually needs one?
4. Should `.github/workflows/ci.yml` exist in Phase 1 (lint/test only), or is that premature
   given the fully local-first approach right now?
5. What should the frontend's local dev origin be, for CORS allow-list purposes (or should this
   be left as a required env var with no default)?
6. Should Phase 1 scaffold empty directories for `rag/`, `ml/`, `workflows/`, `database/` as
   placeholders (matching the PRD's full structure), or should those be created only when their
   respective phases begin?
7. Any existing GitHub repo / remote to push to, or is this purely local until further notice?

---

## 10. Reference: PRD Sections Used to Derive This Document

- §5 Core Architectural Principles (binding constraints)
- §6 High-Level Platform Architecture (component responsibilities)
- §18 Recommended Technology Stack (Python/FastAPI, Docker)
- §19 Project & Folder Structure (repo layout, adapted for backend-only scope)
- §20 API Design (`POST /agents/{department}/query` contract)
- §23 Development Roadmap (Phase 1 objectives, deliverables, success criteria)

