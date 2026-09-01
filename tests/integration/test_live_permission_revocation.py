"""Live permission revocation — same access token denied on next request."""

from app.models.role import Role
from sqlalchemy import select

from tests.conftest import auth_header, login


def test_live_permission_revocation(client, admin_user, finance_manager, db) -> None:
    manager_tokens = login(client, "fin.manager@example.com")
    access = manager_tokens["access_token"]
    headers = auth_header(access)

    ok = client.post("/agents/finance/actions/send_email", headers=headers)
    assert ok.status_code == 200

    admin_tokens = login(client, "admin@example.com", "ChangeMeAdmin123!")
    admin_headers = auth_header(admin_tokens["access_token"])
    manager_role = db.scalar(
        select(Role).where(Role.name == "Manager", Role.department == "finance")
    )
    assert manager_role is not None

    revoked = client.delete(
        f"/auth/admin/roles/{manager_role.id}/permissions/finance.send_email",
        headers=admin_headers,
    )
    assert revoked.status_code == 200
    assert "finance.send_email" not in revoked.json()["permissions"]

    denied = client.post("/agents/finance/actions/send_email", headers=headers)
    assert denied.status_code == 403

    # restore seed grant for other tests
    client.post(
        f"/auth/admin/roles/{manager_role.id}/permissions",
        headers=admin_headers,
        json={"permission_keys": ["finance.send_email"]},
    )
