"""Integration: admin user provisioning gating."""

from app.models.department import Department
from app.models.role import Role
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from tests.conftest import auth_header, login


def _role_for_dept(db, name: str, department_key: str) -> Role:
    role = db.scalar(
        select(Role)
        .options(joinedload(Role.department_rel))
        .join(Department, Role.department_id == Department.id)
        .where(Role.name == name, Department.key == department_key)
    )
    assert role is not None
    return role


def test_admin_can_create_user(client, admin_user, db) -> None:
    admin_tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    assert admin_tokens["identity"]["department"] is None
    assert admin_tokens["identity"]["role"] == "Superadmin"
    role = _role_for_dept(db, "User", "hr")
    dept = db.scalar(select(Department).where(Department.key == "hr"))
    assert dept is not None
    response = client.post(
        "/auth/admin/users",
        headers=auth_header(admin_tokens["access_token"]),
        json={
            "email": "new.hr@example.com",
            "full_name": "New HR",
            "password": "Password123!",
            "department_id": dept.id,
            "role_id": role.id,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["email"] == "new.hr@example.com"
    assert body["department"] == "hr"
    assert body["department_id"] == dept.id


def test_non_admin_cannot_create_user(client, finance_manager, db) -> None:
    tokens = login(client, "fin.manager@example.com")
    role = _role_for_dept(db, "User", "finance")
    dept = db.scalar(select(Department).where(Department.key == "finance"))
    assert dept is not None
    response = client.post(
        "/auth/admin/users",
        headers=auth_header(tokens["access_token"]),
        json={
            "email": "blocked@example.com",
            "full_name": "Blocked",
            "password": "Password123!",
            "department_id": dept.id,
            "role_id": role.id,
        },
    )
    assert response.status_code == 403
