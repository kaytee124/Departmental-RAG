"""Integration: admin RBAC endpoints."""

from tests.conftest import auth_header, login


def test_admin_role_crud_and_grant_list(client, admin_user) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    created = client.post(
        "/auth/admin/roles",
        headers=headers,
        json={
            "name": "Analyst",
            "department": "finance",
            "description": "custom",
        },
    )
    assert created.status_code == 201
    role_id = created.json()["id"]

    granted = client.post(
        f"/auth/admin/roles/{role_id}/permissions",
        headers=headers,
        json={"permission_keys": ["finance.read", "finance.analyze"]},
    )
    assert granted.status_code == 200
    assert set(granted.json()["permissions"]) == {"finance.read", "finance.analyze"}

    listed = client.get("/auth/admin/roles", headers=headers, params={"department": "finance"})
    assert listed.status_code == 200
    assert any(r["id"] == role_id for r in listed.json())

    perms = client.get("/auth/admin/permissions", headers=headers)
    assert perms.status_code == 200
    keys = {p["key"] for p in perms.json()}
    assert "admin.roles.manage" in keys


def test_non_admin_denied_rbac(client, finance_manager) -> None:
    tokens = login(client, "fin.manager@example.com")
    response = client.get(
        "/auth/admin/permissions",
        headers=auth_header(tokens["access_token"]),
    )
    assert response.status_code == 403
