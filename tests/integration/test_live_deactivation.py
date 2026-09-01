"""Live user deactivation — same access token denied on next request."""

from tests.conftest import auth_header, login


def test_live_deactivation(client, admin_user, finance_user) -> None:
    user_tokens = login(client, "fin.user@example.com")
    access = user_tokens["access_token"]
    user_headers = auth_header(access)

    ok = client.post(
        "/agents/finance/query",
        headers=user_headers,
        json={"query": "hello"},
    )
    assert ok.status_code == 200

    admin_tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    deactivated = client.patch(
        f"/auth/admin/users/{finance_user.id}",
        headers=auth_header(admin_tokens["access_token"]),
        json={"is_active": False},
    )
    assert deactivated.status_code == 200
    assert deactivated.json()["is_active"] is False

    denied = client.post(
        "/agents/finance/query",
        headers=user_headers,
        json={"query": "hello again"},
    )
    assert denied.status_code == 401
