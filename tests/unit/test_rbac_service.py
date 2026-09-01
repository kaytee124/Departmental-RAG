"""Unit tests for rbac_service live checks and grant/revoke."""

from app.auth import rbac_service
from app.models.role import Role
from sqlalchemy import select


def test_starter_finance_permissions(db) -> None:
    user_role = db.scalar(select(Role).where(Role.name == "User", Role.department == "finance"))
    manager = db.scalar(select(Role).where(Role.name == "Manager", Role.department == "finance"))
    assert user_role is not None and manager is not None
    assert rbac_service.list_permission_keys_for_role(db, user_role.id) == ["finance.read"]
    assert rbac_service.list_permission_keys_for_role(db, manager.id) == [
        "finance.analyze",
        "finance.generate_reports",
        "finance.read",
        "finance.send_email",
    ]


def test_grant_permissions_returns_only_new_keys(db, clean_users) -> None:
    role = rbac_service.create_role(
        db,
        name="PartialGrant",
        department="finance",
        description="partial",
    )
    _, first = rbac_service.grant_permissions(db, role.id, ["finance.read"])
    assert first == ["finance.read"]

    _, second = rbac_service.grant_permissions(
        db,
        role.id,
        [
            "finance.read",
            "finance.analyze",
            "finance.generate_reports",
            "finance.send_email",
        ],
    )
    assert set(second) == {
        "finance.analyze",
        "finance.generate_reports",
        "finance.send_email",
    }
    assert "finance.read" not in second


def test_grant_and_revoke_live(db, clean_users) -> None:
    role = rbac_service.create_role(
        db,
        name="TempAnalyst",
        department="finance",
        description="ephemeral test role",
    )
    assert rbac_service.role_has_permission(db, role.id, "finance.analyze") is False
    rbac_service.grant_permissions(db, role.id, ["finance.analyze", "finance.read"])
    assert rbac_service.role_has_permission(db, role.id, "finance.analyze") is True
    assert rbac_service.list_permission_keys_for_role(db, role.id) == [
        "finance.analyze",
        "finance.read",
    ]
    rbac_service.revoke_permission(db, role.id, "finance.analyze")
    assert rbac_service.role_has_permission(db, role.id, "finance.analyze") is False
