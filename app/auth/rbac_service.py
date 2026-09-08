"""Role/permission CRUD and LIVE resolution — single source of truth for RBAC checks."""

from __future__ import annotations

import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session, joinedload

from app.models.department import Department
from app.models.permission import Permission
from app.models.role import Role
from app.models.role_permission import RolePermission

logger = logging.getLogger("app.rbac")


def list_permission_keys_for_role(db: Session, role_id: int) -> list[str]:
    rows = db.scalars(
        select(Permission.key)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(RolePermission.role_id == role_id)
        .order_by(Permission.key)
    ).all()
    return list(rows)


def role_has_permission(db: Session, role_id: int, permission_key: str) -> bool:
    exists = db.scalar(
        select(Permission.id)
        .join(RolePermission, RolePermission.permission_id == Permission.id)
        .where(
            RolePermission.role_id == role_id,
            Permission.key == permission_key,
        )
        .limit(1)
    )
    granted = exists is not None
    logger.debug(
        "live permission check",
        extra={
            "role_id": role_id,
            "permission_key": permission_key,
            "granted": granted,
        },
    )
    return granted


def get_role(db: Session, role_id: int) -> Role | None:
    return db.scalar(
        select(Role)
        .options(
            joinedload(Role.permission_links).joinedload(RolePermission.permission),
            joinedload(Role.department_rel),
        )
        .where(Role.id == role_id)
    )


def list_roles(db: Session, department_key: str | None = None) -> list[Role]:
    stmt = select(Role).options(
        joinedload(Role.permission_links).joinedload(RolePermission.permission),
        joinedload(Role.department_rel),
    )
    if department_key is not None:
        stmt = stmt.join(Department, Role.department_id == Department.id).where(
            Department.key == department_key
        )
    return list(db.scalars(stmt.order_by(Role.department_id, Role.name)).unique().all())


def create_role(
    db: Session,
    *,
    name: str,
    department_id: int | None,
    description: str | None = None,
) -> Role:
    role = Role(name=name, department_id=department_id, description=description)
    db.add(role)
    db.commit()
    db.refresh(role)
    return role


def list_permissions(db: Session) -> list[Permission]:
    return list(db.scalars(select(Permission).order_by(Permission.key)).all())


def get_permission_by_key(db: Session, key: str) -> Permission | None:
    return db.scalar(select(Permission).where(Permission.key == key))


def grant_permissions(
    db: Session, role_id: int, permission_keys: list[str]
) -> tuple[Role, list[str]]:
    """Grant permissions idempotently. Returns (role, newly_granted_keys)."""
    role = get_role(db, role_id)
    if role is None:
        raise ValueError(f"Role {role_id} not found")

    newly_granted: list[str] = []
    for key in permission_keys:
        permission = get_permission_by_key(db, key)
        if permission is None:
            raise ValueError(f"Unknown permission key: {key}")
        existing = db.scalar(
            select(RolePermission).where(
                RolePermission.role_id == role_id,
                RolePermission.permission_id == permission.id,
            )
        )
        if existing is None:
            db.add(RolePermission(role_id=role_id, permission_id=permission.id))
            newly_granted.append(key)

    db.commit()
    refreshed = get_role(db, role_id)
    assert refreshed is not None
    return refreshed, newly_granted


def revoke_permission(db: Session, role_id: int, permission_key: str) -> Role:
    permission = get_permission_by_key(db, permission_key)
    if permission is None:
        raise ValueError(f"Unknown permission key: {permission_key}")
    role = get_role(db, role_id)
    if role is None:
        raise ValueError(f"Role {role_id} not found")

    db.execute(
        delete(RolePermission).where(
            RolePermission.role_id == role_id,
            RolePermission.permission_id == permission.id,
        )
    )
    db.commit()
    refreshed = get_role(db, role_id)
    assert refreshed is not None
    return refreshed


def role_to_out_permissions(role: Role) -> list[str]:
    keys = [link.permission.key for link in role.permission_links if link.permission is not None]
    return sorted(keys)
