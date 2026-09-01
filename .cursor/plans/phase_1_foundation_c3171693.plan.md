---
name: Phase 1 Foundation
overview: Scaffold a backend-only FastAPI Phase 1 foundation that proves router → stub department agent → mocked Claude end-to-end, with local Docker CI/CD, Ruff/pre-commit, and GitHub Actions lint+test — matching the brief and your locked answers.
todos:
  - id: tooling
    content: Scaffold uv/pyproject.toml (Python 3.12), Ruff, pre-commit, lint/test/local_ci scripts
    status: completed
  - id: core-claude
    content: Implement config, logging, constants, exceptions, Claude schemas + MockClaudeClient
    status: completed
  - id: agents-api
    content: Implement Agent base, department router, 3 stubs, FastAPI v1 health+agents, main/CORS
    status: completed
  - id: tests
    content: Add unit (router + mock) and integration (query round-trip) tests
    status: completed
  - id: docker-ci
    content: Dockerfile (gunicorn+uvicorn), compose (API only), GitHub Actions lint+test
    status: completed
  - id: docs-git
    content: README + .env.example + local git init (no remote)
    status: completed
isProject: false
---

# Phase 1 — Foundation & Architecture (Build Plan)

## Understanding (locked decisions)

This repo is **FastAPI backend only** (no `frontend/`, no Node). Phase 1 proves one success criterion: a hello-world agent request round-trips **Router → Stub Agent → Mock Claude** in local Docker.

| Decision | Your choice |
|---|---|
| Package manager | **uv** + `pyproject.toml` |
| Python | **3.12** |
| Postgres in Compose | **Defer** (Phase 2) |
| GitHub Actions | **Yes** — lint + test only |
| CORS default | `http://localhost:3000,http://127.0.0.1:3000` |
| Empty `rag/`/`ml/`/`workflows/`/`database/` | **Do not create** |
| Git remote | **Local init only** (no push) |
| ASGI in Docker | **gunicorn + uvicorn workers** |
| Mock Claude payload | **Fixed deterministic** Anthropic-shaped message |
| Lint tooling | **Ruff + pre-commit + `scripts/lint.sh`** now |

Out of scope (will not build): auth/RBAC, real Claude, RAG/DB/ML/workflows, tools, K8s/cloud deploy.

---

## Target architecture

```mermaid
flowchart LR
    Client[curl_or_Swagger] -->|POST_/agents/dept/query| API[api_v1_agents]
    API --> DeptRouter[agents_router]
    DeptRouter -->|finance| Fin[FinanceStub]
    DeptRouter -->|revenue_assurance| RA[RAStub]
    DeptRouter -->|hr| HR[HRStub]
    Fin --> Mock[MockClaudeClient]
    RA --> Mock
    HR --> Mock
    Mock -->|fixed_Message_shape| Fin
    DeptRouter --> Client
```

---

## Repo layout to create

Greenfield workspace today only has [`project plan md files/cursor project 1.md`](project plan md files/cursor project 1.md). Scaffold exactly the brief’s Section 3 tree (backend-only), **without** empty Phase 2+ dirs:

- `app/main.py`, `app/core/{config,logging,constants}.py`
- `app/api/deps.py`, `app/api/v1/{router,health,agents}.py`
- `app/agents/{base,router}.py` + `finance|revenue_assurance|hr/agent.py`
- `app/integrations/claude/{client,schemas}.py`
- `app/schemas/agent.py`, `app/shared/exceptions.py`
- `tests/unit/` + `tests/integration/`
- `deployment/docker/{Dockerfile,docker-compose.local.yml}`
- `scripts/{lint,test,local_ci}.sh`
- `pyproject.toml`, `.env.example`, `.pre-commit-config.yaml`, `.github/workflows/ci.yml`, `README.md`
- `git init` locally only

---

## Implementation details

### 1. Project / tooling
- **`pyproject.toml`**: project metadata, `requires-python = ">=3.12,<3.13"`, deps: FastAPI, uvicorn, gunicorn, pydantic-settings, httpx (tests). Dev: pytest, ruff, pre-commit.
- **uv**: lock via `uv.lock`; scripts use `uv sync` / `uv run`.
- **Ruff**: lint + format; **pre-commit** hooks for ruff; **`scripts/lint.sh`** wraps `uv run ruff check` + `uv run ruff format --check`.

### 2. Config & app shell
- [`app/core/config.py`](app/core/config.py): Pydantic Settings — `CLAUDE_CLIENT_MODE=mock` (default), `CORS_ORIGINS` comma-list defaulting to the two localhost:3000 origins, unused `ANTHROPIC_API_KEY` placeholder only in `.env.example`.
- [`app/main.py`](app/main.py): app factory, CORS, request-id + structured JSON logging middleware, mount `api/v1`.
- Health: `GET /health`, `GET /health/ready` → 200.

### 3. Agents & API
- **Department enum** in constants: `finance`, `revenue_assurance`, `hr`.
- **Abstract `Agent`**: name, system prompt, `handle(query) -> response` (assemble minimal context → Claude → wrap schema).
- **Department router**: registry map; unknown department → `404` (`UnknownDepartmentError`), no silent fallback.
- Three stub agents with **distinct Phase 1 placeholder system prompts**.
- **`POST /api/v1/agents/{department}/query`** (prefix consistent with mounted v1 router): body with user query; response includes assistant content + **`citations: []`** always in Phase 1.

### 4. Mock Claude (deterministic)
- Interface `ClaudeClient.generate(system_prompt, user_message) -> ClaudeResponse`.
- **`MockClaudeClient`**: no HTTP client imports; returns Anthropic Messages–shaped object, e.g.:
  - `id` stable (e.g. `msg_mock_phase1`)
  - `model`: `claude-mock-phase1`
  - content text: `Phase 1 mock response from {department} agent for query: {user_query}.`
  - `stop_reason`: `end_turn`
  - fixed `usage` token counts
- Live mode: `NotImplementedError` + `# TODO(Phase 3)` only — no Anthropic SDK network path.

### 5. Docker / local CI
- **Dockerfile** (multi-stage, Python 3.12-slim): install via uv, run **gunicorn** with **uvicorn workers**.
- **`docker-compose.local.yml`**: API service only (no Postgres).
- **`scripts/test.sh`**: pytest unit + integration (no Docker/DB/network required for tests).
- **`scripts/local_ci.sh`**: sync → lint → test → docker build → compose up (health smoke).
- **`.github/workflows/ci.yml`**: on push/PR — uv + Python 3.12 → lint + test only (no image push/deploy).

### 6. Tests (Definition of Done automation)
- Unit: router dispatches all three departments; unknown → error; mock never does network I/O; mock payload matches fixed shape.
- Integration: `TestClient` round-trip for all three departments asserts mocked content; unknown → 404.

### 7. Docs & git
- **README**: local run (`uv`, compose), mock Claude behavior, live Claude deferred to Phase 3, CORS defaults, how to run lint/test/local_ci.
- **`git init`** only — no remote/push unless you ask later.

---

## Definition of Done checklist (from brief §7)

- Scaffold matches Section 3; no Node/frontend.
- Compose up serves API; `/health` → 200.
- Three department query endpoints → 200 with mock Claude content.
- Unknown department → clean 404.
- `scripts/test.sh` and `scripts/local_ci.sh` succeed without Anthropic key or DB.
- CI workflow exists (lint+test); README documents Phase 1 limits.

---

## Build order (when you approve)

1. uv/`pyproject.toml` + Ruff/pre-commit + scripts skeleton  
2. core config/logging/constants + exceptions + Claude schemas/mock  
3. agents base/router/stubs + API v1 (health + agents) + main  
4. unit + integration tests  
5. Dockerfile + compose + local_ci  
6. GitHub Actions + README + local `git init`
