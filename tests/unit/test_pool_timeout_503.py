"""A DB pool checkout timeout is a busy signal (503 + Retry-After), not a 500."""

from __future__ import annotations

from app.db.session import get_db
from app.main import POOL_BUSY_RETRY_AFTER, create_app
from fastapi.testclient import TestClient
from sqlalchemy.exc import TimeoutError as PoolTimeoutError


def _exhausted_pool():
    raise PoolTimeoutError("QueuePool limit of size 1 overflow 0 reached, connection timed out")
    yield  # pragma: no cover — makes this a generator dependency like get_db


def test_pool_timeout_is_answered_with_503_and_retry_after() -> None:
    app = create_app()
    app.dependency_overrides[get_db] = _exhausted_pool
    client = TestClient(app, raise_server_exceptions=False)

    response = client.post(
        "/auth/login", json={"email": "someone@example.com", "password": "Password123!"}
    )

    assert response.status_code == 503
    assert response.headers["Retry-After"] == str(POOL_BUSY_RETRY_AFTER)
    assert "busy" in response.json()["detail"]
