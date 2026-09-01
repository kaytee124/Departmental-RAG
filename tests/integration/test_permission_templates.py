"""Integration tests for permission-template apply shortcut."""

from app.models.role import Role
from sqlalchemy import select

from tests.conftest import auth_header, login

FINANCE_FULL = {
    "finance.analyze",
    "finance.generate_reports",
    "finance.read",
    "finance.send_email",
}


def test_apply_finance_fullaccess(client, admin_user, db, clean_users) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    created = client.post(
        "/auth/admin/roles",
        headers=headers,
        json={"name": "FinanceBundle", "department": "finance"},
    )
    assert created.status_code == 201
    role_id = created.json()["id"]

    applied = client.post(
        f"/auth/admin/roles/{role_id}/apply-template",
        headers=headers,
        json={"template": "finance_fullaccess"},
    )
    assert applied.status_code == 200
    assert set(applied.json()["permissions"]) == FINANCE_FULL


def test_apply_finance_template_to_hr_rejected(client, admin_user, db, clean_users) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    hr_role = db.scalar(select(Role).where(Role.name == "User", Role.department == "hr"))
    assert hr_role is not None

    response = client.post(
        f"/auth/admin/roles/{hr_role.id}/apply-template",
        headers=headers,
        json={"template": "finance_fullaccess"},
    )
    assert response.status_code == 409


def test_unknown_template_rejected(client, admin_user, db, clean_users) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    finance_role = db.scalar(select(Role).where(Role.name == "User", Role.department == "finance"))
    assert finance_role is not None

    response = client.post(
        f"/auth/admin/roles/{finance_role.id}/apply-template",
        headers=headers,
        json={"template": "not_a_real_template"},
    )
    assert response.status_code == 404


def test_apply_template_idempotent(client, admin_user, db, clean_users) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    created = client.post(
        "/auth/admin/roles",
        headers=headers,
        json={"name": "FinanceIdempotent", "department": "finance"},
    )
    role_id = created.json()["id"]

    first = client.post(
        f"/auth/admin/roles/{role_id}/apply-template",
        headers=headers,
        json={"template": "finance_fullaccess"},
    )
    second = client.post(
        f"/auth/admin/roles/{role_id}/apply-template",
        headers=headers,
        json={"template": "finance_fullaccess"},
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert set(first.json()["permissions"]) == FINANCE_FULL
    assert set(second.json()["permissions"]) == FINANCE_FULL


def test_apply_template_skips_already_held_keys_in_audit(
    client, admin_user, db, clean_users
) -> None:
    """Role already has finance.read; newly_granted omits it (audit uses that list)."""
    from app.auth import rbac_service
    from app.auth.permission_templates import get_template

    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    headers = auth_header(tokens["access_token"])

    created = client.post(
        "/auth/admin/roles",
        headers=headers,
        json={"name": "FinancePartial", "department": "finance"},
    )
    role_id = created.json()["id"]

    granted = client.post(
        f"/auth/admin/roles/{role_id}/permissions",
        headers=headers,
        json={"permission_keys": ["finance.read"]},
    )
    assert granted.status_code == 200
    assert granted.json()["permissions"] == ["finance.read"]

    template = get_template("finance_fullaccess")
    assert template is not None
    # Same grant path apply-template uses; newly_granted drives per-key audit logs.
    _, newly_granted = rbac_service.grant_permissions(db, role_id, template["permissions"])
    assert "finance.read" not in newly_granted
    assert set(newly_granted) == {
        "finance.analyze",
        "finance.generate_reports",
        "finance.send_email",
    }

    applied = client.get(
        "/auth/admin/roles",
        headers=headers,
        params={"department": "finance"},
    )
    assert applied.status_code == 200
    role = next(r for r in applied.json() if r["id"] == role_id)
    assert set(role["permissions"]) == FINANCE_FULL


def test_apply_template_nonexistent_role_returns_404(client, admin_user, clean_users) -> None:
    tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    response = client.post(
        "/auth/admin/roles/999999/apply-template",
        headers=auth_header(tokens["access_token"]),
        json={"template": "finance_fullaccess"},
    )
    assert response.status_code == 404
    assert "not found" in response.json()["detail"].lower()


def test_non_admin_cannot_apply_template(client, finance_manager, db) -> None:
    tokens = login(client, "fin.manager@example.com")
    finance_role = db.scalar(select(Role).where(Role.name == "User", Role.department == "finance"))
    assert finance_role is not None

    response = client.post(
        f"/auth/admin/roles/{finance_role.id}/apply-template",
        headers=auth_header(tokens["access_token"]),
        json={"template": "finance_fullaccess"},
    )
    assert response.status_code == 403
