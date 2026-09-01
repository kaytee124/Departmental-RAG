"""Integration: login and refresh."""

from tests.conftest import login


def test_login_success(client, finance_manager) -> None:
    body = login(client, "fin.manager@example.com")
    assert "access_token" in body
    assert "refresh_token" in body
    identity = body["identity"]
    assert identity["user"] == "Finance Manager"
    assert identity["department"] == "finance"
    assert identity["role"] == "Manager"
    assert set(identity["permissions"]) == {
        "finance.read",
        "finance.analyze",
        "finance.generate_reports",
        "finance.send_email",
    }


def test_login_failure(client, finance_manager) -> None:
    response = client.post(
        "/auth/login",
        json={"email": "fin.manager@example.com", "password": "wrong"},
    )
    assert response.status_code == 401


def test_refresh(client, finance_manager) -> None:
    tokens = login(client, "fin.manager@example.com")
    response = client.post(
        "/auth/refresh",
        json={"refresh_token": tokens["refresh_token"]},
    )
    assert response.status_code == 200
    assert "access_token" in response.json()


def test_finance_user_permissions_from_seed(client, finance_user) -> None:
    body = login(client, "fin.user@example.com")
    assert body["identity"]["permissions"] == ["finance.read"]
