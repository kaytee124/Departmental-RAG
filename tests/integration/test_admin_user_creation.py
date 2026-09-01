"""Integration: admin user provisioning gating."""

from tests.conftest import auth_header, login


def test_admin_can_create_user(client, admin_user, db) -> None:
    from app.models.role import Role
    from sqlalchemy import select

    admin_tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    role = db.scalar(select(Role).where(Role.name == "User", Role.department == "hr"))
    assert role is not None
    response = client.post(
        "/auth/admin/users",
        headers=auth_header(admin_tokens["access_token"]),
        json={
            "email": "new.hr@example.com",
            "full_name": "New HR",
            "password": "Password123!",
            "department": "hr",
            "role_id": role.id,
        },
    )
    assert response.status_code == 201
    assert response.json()["email"] == "new.hr@example.com"


def test_non_admin_cannot_create_user(client, finance_manager, db) -> None:
    from app.models.role import Role
    from sqlalchemy import select

    tokens = login(client, "fin.manager@example.com")
    role = db.scalar(select(Role).where(Role.name == "User", Role.department == "finance"))
    assert role is not None
    response = client.post(
        "/auth/admin/users",
        headers=auth_header(tokens["access_token"]),
        json={
            "email": "blocked@example.com",
            "full_name": "Blocked",
            "password": "Password123!",
            "department": "finance",
            "role_id": role.id,
        },
    )
    assert response.status_code == 403
