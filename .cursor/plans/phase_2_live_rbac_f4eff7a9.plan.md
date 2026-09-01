---
name: Phase 2 Live RBAC
overview: Add local JWT auth and database-backed live RBAC (Postgres + Alembic) so protected agent access is denied without the right department/role, with admin-editable permissions that take effect on the next request — per phase2_live_rbac_enforcement.md and your locked answers.
todos:
  - id: deps-config
    content: Add SQLAlchemy/psycopg/Alembic/PyJWT/passlib; extend config + .env.example
    status: completed
  - id: db-models-migrations
    content: DB session, ORM models, Alembic migrations (schema + catalog + starter roles), Compose Postgres 16
    status: completed
  - id: security-auth-rbac
    content: security.py, IdentityProvider local+entra stub, rbac_service
    status: completed
  - id: api-wiring
    content: deps (live user/dept/perm), auth/admin endpoints with batch grant list, protect agents
    status: completed
  - id: bootstrap-ci
    content: bootstrap_admin.py, local_ci migrations, GitHub Actions Postgres
    status: completed
  - id: tests-docs
    content: Unit/integration/live-revocation tests + Phase 1 lock-ins; README + audit logging
    status: completed
isProject: false
---

# Phase 2 — Auth & Live RBAC

Source brief: [`project plan md files/phase2_live_rbac_enforcement.md`](project plan md files/phase2_live_rbac_enforcement.md). Extends Phase 1; does not rebuild Claude/agent stubs beyond auth wrapping.

## Locked decisions (your answers + brief)

| Topic | Choice |
|---|---|
| Bootstrap | [`scripts/bootstrap_admin.py`](scripts/bootstrap_admin.py) seeds global Admin role + first admin via DB |
| Starter grants | Section 4.4b table as-is (User = read-only; Manager = elevated set per dept) |
| Access TTL | **60 minutes** |
| Refresh TTL | **7 days** |
| Batch grants | `POST .../roles/{id}/permissions` body accepts **`permission_keys: list[str]`** (min length 1) |
| JWT / hashing | **PyJWT** + **passlib[bcrypt]** |
| DB | **Postgres 16** in Compose; **sync** SQLAlchemy 2.0 + **psycopg** (v3) — matches today’s sync FastAPI handlers |

Also locked by the brief: thin JWT (`sub` + `token_type` + `exp`/`iat` only); live DB permission checks; one department per user; no per-user permission overrides; Entra stub only; Phase 1 lock-in tests added this phase.

**Department values:** store and compare using Phase 1 path keys (`finance`, `revenue_assurance`, `hr`) so `require_department` matches `/agents/{department}` literally. Identity snapshot uses the same keys (PRD’s `"Finance"` casing is illustrative).

---

## Target flow

```mermaid
flowchart LR
    Login[POST_/auth/login] --> LocalIdP[LocalIdentityProvider]
    LocalIdP --> Users[(users)]
    LocalIdP --> ThinJWT[thin_access_plus_refresh]
    Query[POST_/agents/dept/query] --> GetUser[get_current_user_live_DB]
    GetUser -->|bad_or_inactive| Deny401[401]
    GetUser --> DeptCheck[require_department]
    DeptCheck -->|mismatch| Deny403[403]
    DeptCheck --> Agent[stub_agent]
    Revoke[admin_revoke_permission] --> RolePerm[(role_permissions)]
    RolePerm -.->|next_request| PermCheck[require_permission_live]
```

---

## Build order

### 1. Dependencies & config
- Add to [`pyproject.toml`](pyproject.toml): `sqlalchemy`, `psycopg[binary]`, `alembic`, `PyJWT`, `passlib[bcrypt]`, `email-validator` (if needed for schemas).
- Extend [`app/core/config.py`](app/core/config.py): `database_url`, `jwt_secret`, `jwt_access_ttl_minutes=60`, `jwt_refresh_ttl_days=7`, `auth_provider_mode: Literal["local","entra"]="local"`, bootstrap-related settings as needed.
- Update [`.env.example`](.env.example) and Compose env.

### 2. DB layer + models + Alembic
- New: [`app/db/session.py`](app/db/session.py), [`app/db/base.py`](app/db/base.py)
- Models: `users`, `roles`, `permissions`, `role_permissions` per brief §4.2
- Alembic under [`app/migrations/`](app/migrations/) (or project-root `alembic/` pointing at `app.models`):
  - `0001` users/roles/permissions/role_permissions tables
  - `0002` seed permission catalog (§4.4a)
  - `0003` seed User/Manager roles + grants (§4.4b)
- Compose: add `postgres:16` service, volume, healthcheck; API `depends_on` healthy Postgres; `DATABASE_URL`.

### 3. Security + IdentityProvider
- [`app/core/security.py`](app/core/security.py): `hash_password` / `verify_password` (passlib bcrypt); `create_access_token` / `create_refresh_token` / `decode_token` (PyJWT, thin claims).
- [`app/auth/base.py`](app/auth/base.py), [`local_provider.py`](app/auth/local_provider.py), [`entra_provider.py`](app/auth/entra_provider.py) stub.
- [`app/auth/rbac_service.py`](app/auth/rbac_service.py): role CRUD, grant/revoke (list), `role_has_permission`, resolve permissions for identity snapshot.

### 4. API deps + endpoints
- Extend [`app/api/deps.py`](app/api/deps.py): `get_db`, `get_current_user` (JWT → live user row, `is_active`), `require_department`, `require_permission`.
- New routers (root paths, no `/api/v1` prefix — same as Phase 1):
  - `POST /auth/login`, `POST /auth/refresh`
  - `POST /auth/admin/users`
  - `POST/GET /auth/admin/roles`, `GET /auth/admin/permissions`
  - `POST /auth/admin/roles/{role_id}/permissions` with `{ "permission_keys": [...] }`
  - `DELETE /auth/admin/roles/{role_id}/permissions/{permission_key}`
- Protect [`app/api/v1/agents.py`](app/api/v1/agents.py): Bearer + live department match (401/403/200).
- Mount via [`app/api/v1/router.py`](app/api/v1/router.py).
- Optional: `/health/ready` probes DB connectivity.

### 5. Bootstrap + CI
- [`scripts/bootstrap_admin.py`](scripts/bootstrap_admin.py): Admin role (`admin.users.create`, `admin.roles.manage`) + first admin user (env-driven email/password/name).
- Update [`scripts/local_ci.sh`](scripts/local_ci.sh): migrate before smoke.
- Update [`.github/workflows/ci.yml`](.github/workflows/ci.yml): Postgres service for integration tests.

### 6. Tests (including Phase 1 lock-ins)
- Unit: security, local provider, rbac_service; **`test_mock_claude_lockin.py`**, **`test_agents_router_lockin.py`**.
- Integration (Postgres): login/refresh; admin user/RBAC gating; starter-role permission sets; **live revocation** (same access token → 403, no refresh); **live deactivation** → 401; agents `401`/`403`/`200`.
- Update existing open agent integration tests to use authenticated fixtures.

### 7. Docs / logging
- Extend structured logs: login success/failure (no password), refresh, 401/403 with identity + check, admin RBAC actions; debug-level live permission outcomes.
- README: local auth temporary, Entra seam (§8), bootstrap how-to, live-enforcement trade-off, Compose + migrate + bootstrap runbook.

---

## Out of scope (unchanged from brief)

Entra SSO, tool/RAG/workflow enforcement, self-signup/reset/MFA, per-user permission overrides, Redis permission cache.

---

## Definition of Done (abbreviated)

Compose Postgres up; migrations seed catalog + starter roles; bootstrap creates admin; login returns thin tokens + §7.2-shaped identity; refresh works; admin RBAC gated; revoke/deactivate take effect next request; agent query proves Phase 2 success criterion; lock-in tests green; no plaintext passwords in logs.
