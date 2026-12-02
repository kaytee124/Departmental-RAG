"""Auth hops must not keep a pooled connection idle in transaction.

Under load every request held its session's connection from the auth query until
the response while waiting for request-pool threads, which exhausted the pool
(`QueuePool limit ... reached`). The user is now loaded in a short-lived session
and the permission check ends its transaction before handing over to the endpoint.
"""

from __future__ import annotations

from app.api.deps import get_current_user, require_any_permission, require_permission
from app.auth import local_provider
from app.auth.local_provider import LocalIdentityProvider
from app.db.session import SessionLocal
from app.schemas.auth import LoginRequest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request

from tests.conftest import login


def _request() -> Request:
    return Request({"type": "http", "headers": [], "method": "GET", "path": "/", "state": {}})


def test_current_user_is_detached_with_role_and_department_loaded(client, ra_user):
    token = login(client, ra_user.email)["access_token"]
    request = _request()

    user = get_current_user(
        request, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    )

    assert user.id == ra_user.id
    assert user.role.name == "User"
    assert user.department_key == "revenue_assurance"
    assert request.state.user_department == "revenue_assurance"


def test_permission_dependencies_release_the_connection(client, ra_user):
    token = login(client, ra_user.email)["access_token"]
    request = _request()
    user = get_current_user(
        request, HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
    )

    session = SessionLocal()
    try:
        assert require_any_permission("revenue_assurance.read")(request, session, user) is user
        assert session.in_transaction() is False
        assert request.state.permission_checked == "revenue_assurance.read"

        assert require_permission("revenue_assurance.read")(request, session, user) is user
        assert session.in_transaction() is False

        try:
            require_permission("admin.users.create")(request, session, user)
        except HTTPException as exc:
            assert exc.status_code == 403
        else:  # pragma: no cover - defensive
            raise AssertionError("RA user must not hold admin.users.create")
        assert session.in_transaction() is False
    finally:
        session.close()


def test_login_verifies_the_password_outside_a_transaction(db, ra_user, monkeypatch):
    session = SessionLocal()
    observed: list[bool] = []
    real_verify = local_provider.verify_password

    def spy(password: str, hashed: str) -> bool:
        observed.append(session.in_transaction())
        return real_verify(password, hashed)

    monkeypatch.setattr(local_provider, "verify_password", spy)
    try:
        result = LocalIdentityProvider().authenticate(
            session, LoginRequest(email=ra_user.email, password="Password123!")
        )
    finally:
        session.close()

    assert observed == [False]  # bcrypt ran with the connection back in the pool
    assert result.user_id == ra_user.id
    assert result.identity.department == "revenue_assurance"
    assert result.identity.role == "User"
    assert "revenue_assurance.read" in result.identity.permissions
