"""Shared pytest fixtures for Phase 2 (Postgres-backed)."""

from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import joinedload

# Ensure settings before app imports cache them
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://eap:eap@localhost:5432/eap?connect_timeout=3",
)
os.environ.setdefault("JWT_SECRET", "test-secret-phase2-must-be-32bytes!!")
os.environ.setdefault("BOOTSTRAP_ADMIN_PASSWORD", "ChangeMeAdmin123!")
os.environ.setdefault("AUTH_PROVIDER_MODE", "local")
os.environ.setdefault("CLAUDE_CLIENT_MODE", "mock")
# CI/unit tests must not call a live Ollama server when Ask runs.
os.environ.setdefault("ASK_LLM_DEFAULT", "claude")
os.environ.setdefault("RAG_VECTOR_BACKEND", "memory")
os.environ.setdefault("RAG_EMBEDDER_MODE", "hash")
os.environ.setdefault("RAG_EMBEDDING_DIMS", "384")
os.environ.setdefault("RAG_MIN_RELEVANCE_SCORE", "0.05")
# Knowledge folder watcher must not scan the real tree during unit tests.
os.environ.setdefault("RAG_SCAN_ENABLED", "false")
# A local .env may switch these on. The reranker model would be downloaded and would
# reorder what the tests assert on; the other two change which chunks a search returns.
os.environ.setdefault("RAG_RERANKER_MODE", "lexical")
os.environ.setdefault("RAG_SPARSE_FALLBACK", "false")
os.environ.setdefault("RAG_COMPACT_TABLES", "false")
# Tests share one database: the app executor must not poll it for queued runs
# that a test seeded on purpose (pickup is exercised explicitly instead).
os.environ.setdefault("RECON_QUEUE_POLL_SECONDS", "0")

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal, reset_db_state  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.department import Department  # noqa: E402
from app.models.role import Role  # noqa: E402
from app.models.user import User  # noqa: E402

_DB_READY = False

_KEEP_ROLES_SQL = (
    "(name IN ('User', 'Manager') AND department_id IS NOT NULL) "
    "OR (name = 'Superadmin' AND department_id IS NULL)"
)


@pytest.fixture(scope="session", autouse=True)
def prepare_database() -> None:
    """Migrate Postgres when reachable; unit-only tests still run without it."""
    global _DB_READY
    get_settings.cache_clear()
    reset_db_state()
    url = os.environ["DATABASE_URL"]
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        engine.dispose()
        cfg = Config("alembic.ini")
        command.upgrade(cfg, "head")
        _DB_READY = True
    except Exception as exc:  # noqa: BLE001 — surface skip reason via fixtures
        _DB_READY = False
        # Keep a breadcrumb for debugging without failing pure unit tests.
        print(f"pytest: Postgres unavailable ({exc!r}); DB fixtures will skip")
    yield


def _require_db() -> None:
    if not _DB_READY:
        pytest.skip("Postgres is not available (start local Docker Postgres to run DB tests)")


@pytest.fixture
def db():
    _require_db()
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client() -> TestClient:
    _require_db()
    get_settings.cache_clear()
    reset_db_state()
    return TestClient(create_app())


@pytest.fixture
def clean_users(db):
    """Remove non-seed users/roles between tests; keep seeded roles/permissions."""
    db.execute(text("DELETE FROM users"))
    db.execute(
        text(
            "DELETE FROM role_permissions WHERE role_id IN "
            f"(SELECT id FROM roles WHERE NOT ({_KEEP_ROLES_SQL}))"
        )
    )
    db.execute(text(f"DELETE FROM roles WHERE NOT ({_KEEP_ROLES_SQL})"))
    db.commit()
    yield
    db.execute(text("DELETE FROM users"))
    db.execute(
        text(
            "DELETE FROM role_permissions WHERE role_id IN "
            f"(SELECT id FROM roles WHERE NOT ({_KEEP_ROLES_SQL}))"
        )
    )
    db.execute(text(f"DELETE FROM roles WHERE NOT ({_KEEP_ROLES_SQL})"))
    db.commit()


def _department_id(db, key: str) -> int:
    dept = db.scalar(select(Department).where(Department.key == key))
    assert dept is not None, f"Missing department {key}"
    return dept.id


def _role_id(db, name: str, department: str | None) -> int:
    stmt = select(Role).options(joinedload(Role.department_rel)).where(Role.name == name)
    if department is None:
        stmt = stmt.where(Role.department_id.is_(None))
    else:
        stmt = stmt.join(Department, Role.department_id == Department.id).where(
            Department.key == department
        )
    role = db.scalar(stmt)
    assert role is not None, f"Missing role {name}/{department}"
    return role.id


def _make_user(
    db,
    *,
    email: str,
    full_name: str,
    department_key: str,
    role_name: str,
) -> User:
    user = User(
        email=email,
        full_name=full_name,
        hashed_password=hash_password("Password123!"),
        department_id=_department_id(db, department_key),
        role_id=_role_id(db, role_name, department_key),
        is_active=True,
    )
    db.add(user)
    db.commit()
    refreshed = db.scalar(
        select(User)
        .options(joinedload(User.department_rel), joinedload(User.role))
        .where(User.id == user.id)
    )
    assert refreshed is not None
    return refreshed


@pytest.fixture
def admin_user(db, clean_users) -> User:
    from app.auth.bootstrap import bootstrap_admin

    user = bootstrap_admin(force=True)
    refreshed = db.scalar(
        select(User)
        .options(joinedload(User.department_rel), joinedload(User.role))
        .where(User.id == user.id)
    )
    assert refreshed is not None
    assert refreshed.department_id is None
    return refreshed


@pytest.fixture
def finance_manager(db, clean_users) -> User:
    return _make_user(
        db,
        email="fin.manager@example.com",
        full_name="Finance Manager",
        department_key="finance",
        role_name="Manager",
    )


@pytest.fixture
def finance_user(db, clean_users) -> User:
    return _make_user(
        db,
        email="fin.user@example.com",
        full_name="Finance User",
        department_key="finance",
        role_name="User",
    )


@pytest.fixture
def ra_user(db, clean_users) -> User:
    return _make_user(
        db,
        email="ra.user@example.com",
        full_name="RA User",
        department_key="revenue_assurance",
        role_name="User",
    )


@pytest.fixture
def ra_manager(db, clean_users) -> User:
    return _make_user(
        db,
        email="ra.manager@example.com",
        full_name="RA Manager",
        department_key="revenue_assurance",
        role_name="Manager",
    )


@pytest.fixture
def hr_user(db, clean_users) -> User:
    return _make_user(
        db,
        email="hr.user@example.com",
        full_name="HR User",
        department_key="hr",
        role_name="User",
    )


def login(client: TestClient, email: str, password: str = "Password123!") -> dict:
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def auth_header(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}
