"""Shared pytest fixtures for Phase 2 (Postgres-backed)."""

from __future__ import annotations

import os

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text

# Ensure settings before app imports cache them
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql+psycopg://eap:eap@localhost:5432/eap?connect_timeout=3",
)
os.environ.setdefault("JWT_SECRET", "test-secret-phase2-must-be-32bytes!!")
os.environ.setdefault("AUTH_PROVIDER_MODE", "local")
os.environ.setdefault("CLAUDE_CLIENT_MODE", "mock")
os.environ.setdefault("RAG_QDRANT_URL", ":memory:")
os.environ.setdefault("RAG_EMBEDDER_MODE", "hash")
os.environ.setdefault("RAG_MIN_RELEVANCE_SCORE", "0.05")

from app.core.config import get_settings  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.db.session import SessionLocal, reset_db_state  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models.role import Role  # noqa: E402
from app.models.user import User  # noqa: E402

_DB_READY = False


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
            "(SELECT id FROM roles WHERE NOT ("
            "(name IN ('User', 'Manager') AND department IS NOT NULL) "
            "OR (name = 'Admin' AND department IS NULL)"
            "))"
        )
    )
    db.execute(
        text(
            "DELETE FROM roles WHERE NOT ("
            "(name IN ('User', 'Manager') AND department IS NOT NULL) "
            "OR (name = 'Admin' AND department IS NULL)"
            ")"
        )
    )
    db.commit()
    yield
    db.execute(text("DELETE FROM users"))
    db.execute(
        text(
            "DELETE FROM role_permissions WHERE role_id IN "
            "(SELECT id FROM roles WHERE NOT ("
            "(name IN ('User', 'Manager') AND department IS NOT NULL) "
            "OR (name = 'Admin' AND department IS NULL)"
            "))"
        )
    )
    db.execute(
        text(
            "DELETE FROM roles WHERE NOT ("
            "(name IN ('User', 'Manager') AND department IS NOT NULL) "
            "OR (name = 'Admin' AND department IS NULL)"
            ")"
        )
    )
    db.commit()


def _role_id(db, name: str, department: str | None) -> int:
    stmt = select(Role).where(Role.name == name)
    if department is None:
        stmt = stmt.where(Role.department.is_(None))
    else:
        stmt = stmt.where(Role.department == department)
    role = db.scalar(stmt)
    assert role is not None, f"Missing role {name}/{department}"
    return role.id


@pytest.fixture
def admin_user(db, clean_users) -> User:
    from app.auth.bootstrap import bootstrap_admin

    user = bootstrap_admin(force=True)
    refreshed = db.scalar(select(User).where(User.id == user.id))
    assert refreshed is not None
    return refreshed


@pytest.fixture
def finance_manager(db, clean_users) -> User:
    role_id = _role_id(db, "Manager", "finance")
    user = User(
        email="fin.manager@example.com",
        full_name="Finance Manager",
        hashed_password=hash_password("Password123!"),
        department="finance",
        role_id=role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def finance_user(db, clean_users) -> User:
    role_id = _role_id(db, "User", "finance")
    user = User(
        email="fin.user@example.com",
        full_name="Finance User",
        hashed_password=hash_password("Password123!"),
        department="finance",
        role_id=role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def ra_user(db, clean_users) -> User:
    role_id = _role_id(db, "User", "revenue_assurance")
    user = User(
        email="ra.user@example.com",
        full_name="RA User",
        hashed_password=hash_password("Password123!"),
        department="revenue_assurance",
        role_id=role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def ra_manager(db, clean_users) -> User:
    role_id = _role_id(db, "Manager", "revenue_assurance")
    user = User(
        email="ra.manager@example.com",
        full_name="RA Manager",
        hashed_password=hash_password("Password123!"),
        department="revenue_assurance",
        role_id=role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def hr_user(db, clean_users) -> User:
    role_id = _role_id(db, "User", "hr")
    user = User(
        email="hr.user@example.com",
        full_name="HR User",
        hashed_password=hash_password("Password123!"),
        department="hr",
        role_id=role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def login(client: TestClient, email: str, password: str = "Password123!") -> dict:
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def auth_header(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}
