---
name: Phase 2 Auth & Live RBAC
overview: Build a local-user login + JWT identity system and a database-backed, admin-editable
  role/permission model — so an admin can create roles like "Finance Analyst" (read-only) and
  "Finance Manager" (read + generate_reports + send_email) per department, and grant/revoke
  individual permissions on a role at runtime. Every protected request re-checks the caller's
  permissions live against the database rather than trusting claims baked into the access token,
  so a revoked permission or a deactivated user takes effect on the very next request — no wait
  for token refresh or expiry. Uses the same swappable IdentityProvider abstraction as before so
  real Microsoft 365 / Entra ID SSO can be dropped in later without touching the router, RBAC
  checks, or agent code.
locked_decisions:
  - Phase 1 lock-in tests: added now, in this phase.
  - Dev-stage user provisioning: protected admin-only API endpoint (with a one-time bootstrap
    seed for the very first admin — see Section 9).
  - Department scope: one department per user, matching PRD §7.2's identity payload literally.
  - Permission model: database-backed roles and permissions, not a static code map. An admin
    creates roles per department and grants/revokes permissions on a role via API, at runtime.
    Permissions remain attached to roles, never to individual users directly.
  - Permission enforcement: LIVE, not JWT-cached. Every protected request re-checks the caller's
    department, role, and permissions against the database at request time. The access token is
    reduced to a thin bearer credential (proves "this user authenticated recently"); it does not
    carry authoritative permission claims. Accepted trade-off: one extra indexed DB query per
    protected request, judged acceptable given current team size, in exchange for immediate
    revocation with no staleness window.
  - Starter roles: seed a "User" and "Manager" role for each of Finance, Revenue Assurance, and
    HR, with an initial permission grant per role (Section 4.4b) — explicitly provisional,
    intended to be adjusted via the admin API as the project continues.
isProject: false
---

# Phase 2 — Auth & Live RBAC (Build Plan)

> **Source of truth:** `PRD_Enterprise_AI_Platform.pdf`, primarily §7 (Authentication, Identity &
> Authorization), §23 Phase 2 roadmap row, and the glossary definition of RBAC. Where this
> document deviates from the PRD's literal Phase 2 description ("SSO integration") or from a
> conventional stateless-JWT design, the deviation is intentional, explicit, and reversible — see
> Section 1.2 and Section 4.4.

---

## 0. Rules of Engagement (carried forward from Phase 1)

1. **Ask before assuming.** This document locks in five decisions from this session
   (provisioning method, department scope, lock-in tests, dynamic RBAC, live enforcement, starter
   roles) — anything *not* locked here or in the PRD is an open question in Section 9, not a
   guess to make silently.
2. **Backend-only, Python/FastAPI, no Node.** Unchanged from Phase 1.
3. **Local-first.** Everything in Phase 2 runs against local Docker/Postgres. No Entra ID, no
   Microsoft Graph calls, no external IdP network dependency yet.
4. **Same abstraction discipline as the Claude mock.** An `IdentityProvider` interface, a
   `LocalIdentityProvider` (built now), and an `EntraIdentityProvider` stub (left as
   `NotImplementedError` + `# TODO(Phase X)`, wired later). **No code downstream of the identity
   payload — router, RBAC checks, agents — should ever know or care which provider produced it.**

### 1.1 Phase 2 Definition (per PRD §23, Roadmap Table)

| Field | PRD Text |
|---|---|
| **Phase** | 2. Auth & Permissions |
| **Objective** | SSO integration, RBAC model |
| **Key Deliverables** | Working login, identity payload, permission enforcement middleware |
| **Success Criteria** | Access to a protected agent endpoint is correctly denied without the right role. |

### 1.2 Explicit, Flagged Deviation from "SSO Integration"

The PRD's Phase 2 row says "SSO integration." Per your direction, **this phase does not
integrate Microsoft Entra ID yet.** Instead, it builds a local user store and a local login flow
that produces the *exact same identity payload shape* PRD §7.2 specifies:

```json
{
  "user": "John Mensah",
  "department": "Finance",
  "role": "Manager",
  "permissions": ["finance.read", "finance.analyze", "finance.generate_reports"]
}
```

This is a deliberate substitution of the **identity provider** only. See Section 8 for exactly
what the later Entra ID swap will involve.

**One PRD principle this temporarily overrides, on the record:** PRD §7.1 states "the platform
does not maintain a separate password store" — a production-mode principle predicated on SSO
existing. Since SSO doesn't exist yet in dev, Phase 2 necessarily maintains a local,
hashed-password user table *for local development only*, clearly documented as temporary and
removable once Entra ID integration lands.

### 1.3 Explicitly Out of Scope for Phase 2

- Microsoft Entra ID / OAuth2 / OIDC integration itself (future phase, see Section 8).
- Tool-layer *enforcement* — the permission catalog anticipates capability keys like
  `finance.generate_reports` and `finance.send_email` so roles can be granted them now, but no
  tool actually checks them yet.
- RAG retrieval-filter permission checks (PRD §11.4) — RAG doesn't exist until Phase 3.
- Workflow approval-checkpoint enforcement — belongs to the Workflow Orchestration phase.
- Self-service signup, password reset flows, MFA.
- **Per-user permission overrides.** Different access = a different role, not a per-user
  exception. This is what keeps the system RBAC per the PRD glossary.
- A permission-check caching layer (e.g. Redis). Live DB checks are the Phase 2 design; if query
  volume ever becomes a real cost at scale, a short-TTL cache in front of the permission check is
  a natural later optimization — noted in Section 4.4c, not built now.
- Any real user data. Phase 2 users are synthetic dev/test accounts only.

---

## 2. Target Flow

```mermaid
flowchart LR
    subgraph Login
        LoginReq[POST /auth/login] --> LocalIdP[LocalIdentityProvider]
        LocalIdP -->|verify hash| UsersTable[(users table)]
        LocalIdP -->|resolve via role_id, for display only| RolePermJoin[roles JOIN role_permissions JOIN permissions]
        LocalIdP --> IdentityPayload[Identity Payload]
        IdentityPayload --> JWTIssue[Issue thin access + refresh JWT\nsub, exp only — no permission claims]
        JWTIssue --> LoginResp[200: tokens + identity]
    end

    subgraph ProtectedQuery
        Req[POST /agents/finance/query\nAuthorization: Bearer token] --> AuthDep[get_current_user:\ndecode JWT -> user_id\nfetch user row live -\nchecks is_active]
        AuthDep -->|invalid/missing/expired token or inactive user| Deny401[401 Unauthorized]
        AuthDep -->|valid, active| DeptCheck[require_department:\nlive user.department == path department?]
        DeptCheck -->|mismatch| Deny403a[403 Forbidden]
        DeptCheck -->|match| PermCheck[require_permission if needed:\nlive query role_permissions\nfor this user's current role_id]
        PermCheck -->|not granted right now| Deny403b[403 Forbidden]
        PermCheck -->|granted right now| Agent[Stub Department Agent]
        Agent --> Claude[MockClaudeClient]
        Claude --> Resp[200: response]
    end

    subgraph AdminRBAC
        RevokeReq[DELETE /auth/admin/roles/id/permissions/key\nrevoke finance.send_email] --> AdminCheck[require_permission admin.roles.manage, live]
        AdminCheck -->|allowed| RolePermTable[(role_permissions table)]
        RolePermTable -.->|next request, no refresh needed| PermCheck
    end
```

Because permission checks are live, the dotted line matters: an admin revoking a permission is
visible to the *very next* protected request that user makes, regardless of how much time is
left on their access token.

| PRD §7.3 Layer | Enforcement Point | Phase 2 Status |
|---|---|---|
| Agent access | Department Router | **Built now**, live — mismatch → 403 |
| Tool access | Tool Layer permission check | Catalog keys + live-check pattern ready; enforcement deferred |
| Document access | RAG retrieval filter | Deferred — no RAG yet |
| Action approval | Workflow Orchestration | Deferred — no workflows yet |

---

## 3. Repo Structure — Additions to the Phase 1 Tree

```
app/
├── core/
│   ├── config.py              # EXTEND: JWT + auth settings, AUTH_PROVIDER_MODE
│   └── security.py            # NEW: password hashing, JWT encode/decode (thin claims only)
├── db/
│   ├── session.py             # NEW: SQLAlchemy engine/session, get_db dependency
│   └── base.py                # NEW: declarative base, model registry
├── models/
│   ├── user.py                 # NEW: User ORM model (role_id FK)
│   ├── role.py                 # NEW: Role ORM model (name, department)
│   ├── permission.py           # NEW: Permission ORM model (key, description) — fixed catalog
│   └── role_permission.py      # NEW: RolePermission join table (role_id, permission_id)
├── migrations/                  # NEW: Alembic — env.py, versions/
│   └── versions/
│       ├── 0001_create_users.py
│       ├── 0002_create_roles_permissions.py
│       ├── 0003_seed_permission_catalog.py    # fixed capability keys — Section 4.4a
│       └── 0004_seed_starter_roles.py          # User + Manager per department — Section 4.4b
├── auth/
│   ├── base.py                 # NEW: abstract IdentityProvider interface
│   ├── local_provider.py       # NEW: LocalIdentityProvider (Phase 2 impl)
│   ├── entra_provider.py       # NEW: EntraIdentityProvider — NotImplementedError stub
│   └── rbac_service.py         # NEW: role/permission CRUD + LIVE resolution/check functions,
│                                #      used both by the admin endpoints and by api/deps.py's
│                                #      per-request permission checks (single source of truth)
├── schemas/
│   ├── auth.py                  # NEW: LoginRequest, TokenResponse, IdentityPayload, UserCreate
│   ├── rbac.py                  # NEW: RoleCreate, RoleOut, PermissionOut, GrantPermissionRequest
│   └── agent.py                 # UNCHANGED from Phase 1
├── api/
│   ├── deps.py                   # EXTEND: get_current_user (live user lookup), require_department()
│   │                              #         (live), require_permission() (live DB check per call)
│   └── v1/
│       ├── router.py             # EXTEND: mount auth + admin_rbac routers
│       ├── auth.py               # NEW: POST /auth/login, POST /auth/refresh
│       ├── admin_users.py        # NEW: POST /auth/admin/users
│       ├── admin_rbac.py         # NEW: role + permission admin endpoints
│       └── agents.py             # EXTEND: inject get_current_user + department + (future) permission checks
├── agents/
│   └── router.py                 # EXTEND: enforce identity.department == requested department
scripts/
└── bootstrap_admin.py            # NEW: one-time local script — seeds an "Admin" role (global,
                                   #      not department-scoped) + the first admin user (Section 9)
tests/
├── unit/
│   ├── test_security.py              # NEW: hashing + JWT encode/decode round-trip
│   ├── test_local_provider.py        # NEW: auth success/failure cases
│   ├── test_rbac_service.py          # NEW: create role, grant/revoke, live has_permission() checks
│   ├── test_mock_claude_lockin.py        # NEW (this phase): pins MockClaudeClient payload shape
│   └── test_agents_router_lockin.py      # NEW (this phase): pins Phase 1 router dispatch contract
└── integration/
    ├── test_auth_login.py                # NEW: login success/failure, token issuance
    ├── test_admin_user_creation.py       # NEW: provisioning endpoint permission gating
    ├── test_admin_rbac_endpoints.py      # NEW: create role, grant/revoke, non-admin denied
    ├── test_live_permission_revocation.py # NEW: revoke mid-session, next request denied immediately
    ├── test_live_deactivation.py          # NEW: deactivate user mid-session, next request 401
    └── test_agents_query_protected.py    # NEW: 401 no token / 403 wrong dept / 200 correct dept
deployment/docker/
└── docker-compose.local.yml         # EXTEND: add Postgres service
```

---

## 4. Component Build Instructions

### 4.1 Database Layer (Postgres Enters Here)

- Add a `postgres` service to `docker-compose.local.yml`, dev credentials via env vars, a named
  volume for persistence.
- `app/db/session.py`: SQLAlchemy engine + `SessionLocal` + `get_db()` FastAPI dependency.
- **Alembic** for migrations (`app/migrations/`) — real schema history from day one.

### 4.2 Schema: Users, Roles, Permissions, Role-Permissions

| Table | Columns | Notes |
|---|---|---|
| `users` | `id`, `email` (unique), `full_name`, `hashed_password`, `department`, `role_id` (FK → `roles.id`), `is_active`, `created_at`, `updated_at` | Single department per user, per locked decision. |
| `roles` | `id`, `name`, `department`, `description`, `created_at` | A role belongs to exactly one department (a "Manager" role in Finance and a "Manager" role in HR are different rows). Admin-creatable. |
| `permissions` | `id`, `key`, `description`, `created_at` | **Fixed catalog**, migration-seeded — see 4.4a. Not admin-creatable in Phase 2. |
| `role_permissions` | `role_id` (FK), `permission_id` (FK), composite PK | The admin-editable join, and — new in this revision — **the table every protected request reads from directly**, not just at login. |

### 4.3 Password Hashing (`app/core/security.py`)

- Modern, salted hashing (bcrypt or argon2 via `passlib`). Never roll your own.
- `hash_password(plain) -> str`, `verify_password(plain, hashed) -> bool`.
- No plaintext password ever touches a log line.

### 4.4 RBAC Source of Truth: Database-Backed, Admin-Editable, Live-Checked

Permissions are still never stored directly on a user — only resolved via `role_id`. What's new
in this revision is *when* they're resolved: not once at login and cached in the token, but
**fresh, on every protected request**, per your decision below.

#### 4.4a Fixed Permission Catalog (unchanged from prior draft, migration-seeded)

```
finance.read
finance.analyze
finance.generate_reports
finance.send_email
revenue_assurance.read
revenue_assurance.analyze
revenue_assurance.generate_reports
revenue_assurance.send_email
hr.read
hr.draft_documents
admin.users.create
admin.roles.manage
```

A permission key is only meaningful if some code actually checks for it. The catalog grows only
when a migration adds a row alongside an actual new capability check — it is not admin-creatable
through the API. **Which roles hold which existing keys is fully dynamic and admin-controlled.**

#### 4.4b Seeded Starter Roles (New — Per Your Decision)

`0004_seed_starter_roles.py` creates one **User** and one **Manager** role per department, with
an initial grant matching the split you described — read-only for the base role, read plus the
elevated actions for the manager role. These are **starting defaults, explicitly provisional**;
nothing about the schema privileges them over any role created later via the admin API, and
they're expected to be tuned as the project continues:

| Department | Role | Granted Permissions |
|---|---|---|
| Finance | User | `finance.read` |
| Finance | Manager | `finance.read`, `finance.analyze`, `finance.generate_reports`, `finance.send_email` |
| Revenue Assurance | User | `revenue_assurance.read` |
| Revenue Assurance | Manager | `revenue_assurance.read`, `revenue_assurance.analyze`, `revenue_assurance.generate_reports`, `revenue_assurance.send_email` |
| HR | User | `hr.read` |
| HR | Manager | `hr.read`, `hr.draft_documents` |

The global **Admin** role (holding `admin.users.create` and `admin.roles.manage`) is intentionally
**not** part of this migration — it's created by `scripts/bootstrap_admin.py` instead, alongside
the actual first admin user, because it's tied to real (even if synthetic-dev) credentials rather
than pure scaffolding. Departmental starter roles carry no credentials, so seeding them in a
plain migration is safe; the Admin role's *account* is not.

#### 4.4c Live Enforcement — No Staleness Window (Revised Per Your Decision)

**Every protected request re-checks the caller's department and permissions against the database
at request time.** The access token is reduced to a thin bearer credential — it proves who
recently authenticated, nothing more. Concretely:

- `require_department(expected)` reads the *current* `user.department` from the DB-fetched user
  row (fetched fresh in `get_current_user`, not from a JWT claim).
- `require_permission(key)` runs a live, indexed query — effectively "does this user's *current*
  `role_id` have `key` in `role_permissions` right now?" — on every call, not once at login.
- A revoked permission takes effect on the caller's **very next request** — no refresh needed.
- A deactivated user (`is_active = false`) is locked out on their **very next request** too, for
  the same reason — this falls out of the same design "for free" and is worth having: it wasn't
  explicitly asked for, but it's the same mechanism, so it's included and tested (Section 7).
- A role reassignment (moving a user from "User" to "Manager") also takes effect immediately.

**Trade-off, accepted explicitly:** this adds roughly one extra indexed DB query per protected
request (plus a second, smaller one on endpoints using `require_permission`) versus a
pure-stateless-JWT design. At current team size this is a non-issue. If it ever becomes one, the
natural fix — not built now — is a short-TTL cache (Redis is already in the PRD's recommended
stack, §18) sitting in front of `rbac_service`'s permission-check function, invalidated on
grant/revoke. Noted for later, out of scope here.

### 4.5 Identity Provider Abstraction (`app/auth/base.py`, `local_provider.py`, `entra_provider.py`)

```python
class IdentityProvider(ABC):
    @abstractmethod
    def authenticate(self, credentials: LoginRequest) -> IdentityPayload: ...
```

- `LocalIdentityProvider`: looks up the user by email, verifies password hash, resolves the
  *current* effective permission list (for the login response body only — see 4.6) via a join,
  returns an `IdentityPayload`. Raises `InvalidCredentialsError` on failure without revealing
  whether the email exists.
- `EntraIdentityProvider`: `NotImplementedError` + `# TODO(Phase X)`. Not wired to any endpoint.
- Selection via `AUTH_PROVIDER_MODE: Literal["local", "entra"] = "local"`.

### 4.6 JWT Issuance & Validation — Thin Tokens (Revised)

Because enforcement is live, the token doesn't need to carry authoritative claims anymore:

- **Access token claims**: `sub` (user id), `token_type: "access"`, `exp`, `iat`. That's it — no
  department, role, or permissions baked in. They're looked up fresh on every request instead.
- **Refresh token claims**: `sub`, `token_type: "refresh"`, `exp`. Used only to mint a new access
  token via `POST /auth/refresh`.
- Because permission freshness no longer depends on token age, access-token TTL is now a general
  security-hygiene decision (limiting a stolen token's window) rather than an RBAC-correctness
  one — still worth setting deliberately (Section 9), just lower-stakes than in the prior draft.
- The **login response body** still returns a full `IdentityPayload` (department, role name,
  resolved permissions) for the client's convenience/display — that snapshot is informational
  only; it is never what an endpoint trusts for an authorization decision.
- Sign with a symmetric secret from `core/config.py` in dev; Entra ID integration moves this to
  asymmetric JWKS-based verification (Section 8).

### 4.7 Endpoints (`app/api/v1/auth.py`, `admin_users.py`, `admin_rbac.py`, PRD §20)

| Endpoint | Purpose | Guard |
|---|---|---|
| `POST /auth/login` | Email/password → tokens + identity snapshot | none (public) |
| `POST /auth/refresh` | Refresh token → new access token | valid refresh token |
| `POST /auth/admin/users` | Create a user with `department` + `role_id` + credentials | `require_permission("admin.users.create")`, live |
| `POST /auth/admin/roles` | Create a role: `{name, department, description?}` | `require_permission("admin.roles.manage")`, live |
| `GET /auth/admin/roles` | List roles, optionally filtered by department | `require_permission("admin.roles.manage")`, live |
| `GET /auth/admin/permissions` | List the fixed permission catalog | `require_permission("admin.roles.manage")`, live |
| `POST /auth/admin/roles/{role_id}/permissions` | Grant a permission to a role | `require_permission("admin.roles.manage")`, live |
| `DELETE /auth/admin/roles/{role_id}/permissions/{permission_key}` | Revoke a permission from a role | `require_permission("admin.roles.manage")`, live |

### 4.8 RBAC Dependencies (`app/api/deps.py`) — Live, Not Claims-Based

- `get_current_user(token) -> AuthenticatedUser`: decodes the JWT for `sub` only, **fetches the
  user row from the DB** (checks `is_active`, gets current `department` and `role_id`). Raises
  `401` on missing/invalid/expired token *or* an inactive/deleted user.
- `require_department(expected)`: compares the live-fetched `department` to the path param.
  Raises `403` on mismatch.
- `require_permission(key)`: calls `rbac_service.role_has_permission(db, role_id, key)` — a live
  query — on every invocation. Raises `403` if not currently granted.

### 4.9 Wiring into the Phase 1 Agent Endpoint

`POST /agents/{department}/query` requires:
1. A valid, non-expired access token for an active user (`get_current_user`) → else `401`.
2. Live `department` match (`require_department`) → else `403`.

This is the automated proof of the Phase 2 success criterion, now with the added guarantee that
it's re-proven on every single request, not just at token-issue time.

### 4.10 Audit Logging Additions

Extend Phase 1's structured logging to capture: login success/failure (never the password),
token refresh, every `401`/`403` denial with identity + what was checked, and every RBAC-admin
action (role created, permission granted/revoked, by whom). Given live enforcement, it's also
worth logging **each live permission check's outcome at debug level** during early development —
cheap now, and useful for verifying the "revoke takes effect immediately" behavior manually
before the automated test suite is trusted end-to-end.

---

## 5. Lock-In Tests (Added This Phase, Per Your Answer)

- **`test_mock_claude_lockin.py`** — pins `MockClaudeClient.generate()`'s exact response shape.
- **`test_agents_router_lockin.py`** — pins the Phase 1 department router's dispatch contract.

---

## 6. Docker / Local CI Changes

- `docker-compose.local.yml`: add a `postgres` service (dev creds, named volume, healthcheck).
- `scripts/local_ci.sh`: run Alembic migrations (catalog + starter-role seeds) before the smoke
  check.
- `.github/workflows/ci.yml`: add a Postgres service container for the integration test job.

---

## 7. Testing Requirements

- **Unit**: hashing round-trip; JWT encode/decode with the new thin claim set; `rbac_service`'s
  `role_has_permission()` function directly; `LocalIdentityProvider` success/failure paths; the
  two lock-in tests from Section 5.
- **Integration**:
  - Full login flow, thin-token issuance, `POST /auth/refresh`.
  - Role/permission admin CRUD, correctly gated.
  - **`test_live_permission_revocation.py`** (new, central to this revision): log in as a
    Finance Manager, successfully call an endpoint requiring `finance.send_email`, have an admin
    revoke that permission from the Manager role, call the **same still-valid access token**
    again — assert `403`, with **no refresh call in between**.
  - **`test_live_deactivation.py`** (new): log in, deactivate the user via an admin action,
    reuse the same still-valid access token — assert `401`.
  - Starter-role scenario: confirm a Finance "User" resolves to exactly `["finance.read"]` and a
    Finance "Manager" resolves to the full four-permission set from 4.4b, straight out of the
    seed migration with no admin action required.
  - `POST /agents/{department}/query`: `401` no token, `403` wrong department, `200` correct
    department — the core Phase 2 success criterion.
- No test depends on Entra ID or external network — only the local Postgres test/CI container.

---

## 8. Future Entra ID Integration (Not Built Now — Documented So the Seam Is Real)

1. Implement `EntraIdentityProvider.authenticate()` / an OIDC callback handler.
2. Validate Entra ID tokens against Microsoft's JWKS endpoint.
3. Map the confirmed Entra ID identity to a `department` + `role_id` in the existing
   `users`/`roles` tables — the live role/permission model built in this phase keeps working
   unchanged; only *how a user gets assigned a role* changes.
4. Flip `AUTH_PROVIDER_MODE` to `entra` in non-dev environments.
5. Decide the fate of the local `users` table and the admin endpoints — likely restricted to a
   break-glass use case once Entra ID is the source of truth for *who* someone is, while the
   role/permission tables remain the platform's own RBAC store (Entra ID is unlikely to model
   `finance.generate_reports`-style application permissions natively).

**Nothing in `api/deps.py`, `agents/router.py`, `rbac_service.py`, or any agent code should need
to change.** The live-check design in this revision makes that even more true than the prior
draft — there's no token-shape coupling to unwind, since the token never carried claims to begin
with.

---

## 9. Open Questions — Ask Before Building

1. **Bootstrap chicken-and-egg**: recommended resolution is still
   `scripts/bootstrap_admin.py` — a one-time local script that inserts the global `Admin` role
   (both admin permissions granted) and one admin user, directly via the DB session. Confirm, or
   state a preference.
2. **Starter-role permission grants**: Section 4.4b proposes a concrete default split. You've
   already signed off on "seed User/Manager per department, re-evaluate later" — confirm the
   specific grants in that table match your intent, or adjust before `0004` is written (easy to
   change either way, since it's admin-editable after the fact regardless).
3. **Access token TTL**: now a general security-hygiene choice rather than an RBAC-freshness one
   (Section 4.6) — still needs a number (e.g. 15–60 min?) and a refresh-token TTL (e.g. 7–30
   days?).
4. **Batch permission grants**: should the grant endpoint accept one permission key per call, or
   also a list in one request?
5. **JWT / hashing libraries**: `python-jose` or `PyJWT`; `passlib` (bcrypt) or `argon2-cffi` —
   confirm before locking dependencies.
6. **Postgres version / async**: specific image/version; sync SQLAlchemy vs. `asyncpg` + async
   SQLAlchemy given the extra live query per request now sits on the hot path.

---

## 10. Definition of Done for Phase 2

- [ ] Postgres wired into local Docker Compose; Alembic migrations create `users`, `roles`,
      `permissions`, `role_permissions`, seed the permission catalog (4.4a) and the starter
      User/Manager roles per department (4.4b).
- [ ] `scripts/bootstrap_admin.py` seeds the Admin role and one admin user.
- [ ] `POST /auth/login` returns thin access + refresh tokens and a correct identity snapshot
      shaped per PRD §7.2.
- [ ] `POST /auth/refresh` issues a working new access token.
- [ ] Role/permission admin endpoints work for an admin identity and `403` for a non-admin one.
- [ ] **Demonstrated end-to-end**: Finance "User" resolves to read-only; Finance "Manager"
      resolves to read + analyze + generate_reports + send_email, straight from the seed.
- [ ] **Demonstrated end-to-end (new)**: revoking a permission from a role denies a still-valid
      access token's very next request for that permission — no refresh required.
- [ ] **Demonstrated end-to-end (new)**: deactivating a user denies their still-valid access
      token's very next request — no refresh required.
- [ ] `POST /agents/{department}/query`: `401` no/invalid token, `403` wrong department, `200`
      correct department — the PRD Phase 2 success criterion, automated.
- [ ] Permissions are never stored directly on a user, and never trusted from a token claim —
      only resolved live via `role_id` → `role_permissions` → `permissions` at request time.
- [ ] Lock-in tests from Phase 1 pass.
- [ ] No plaintext password appears in logs; auth/RBAC-admin events are structured-logged.
- [ ] README documents: local-only auth is temporary, what Section 8 changes when Entra ID
      lands, how to run `bootstrap_admin.py`, and the live-enforcement design + its accepted DB
      load trade-off from Section 4.4c.
- [ ] Phase 1's Claude mock, agent stubs, and router dispatch logic are unmodified beyond
      wrapping with auth dependencies — confirmed by the Section 5 lock-in tests staying green.

---

## 11. Reference: PRD Sections Used to Derive This Document

- §5 Core Architectural Principles (least privilege, separation of concerns, full auditability)
- §7 Authentication, Identity & Authorization (identity payload shape, RBAC table, department
  isolation)
- §16 Logging, Monitoring & Audit ("User actions" event category)
- §17 Data & Database Architecture (relational store for identity/session/permission data)
- §18 Recommended Technology Stack (Redis noted as the natural future caching layer, not built now)
- §20 API Design (`/auth/login`, `/auth/refresh` endpoint names)
- §23 Development Roadmap (Phase 2 objectives, deliverables, success criteria)
- Glossary — RBAC definition ("granting permissions based on a user's assigned role rather than
  individually")
