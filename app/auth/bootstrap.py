"""Bootstrap Superadmin role + first department-less admin user."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.auth import rbac_service
from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.role import Role
from app.models.user import User

SUPERADMIN_PERMISSIONS = [
    "admin.users.create",
    "admin.roles.manage",
    "admin.departments.manage",
]
SUPERADMIN_ROLE_NAME = "Superadmin"


def bootstrap_admin(*, force: bool = False) -> User:
    settings = get_settings()
    db = SessionLocal()
    try:
        admin_role = db.scalar(
            select(Role).where(
                Role.name == SUPERADMIN_ROLE_NAME,
                Role.department_id.is_(None),
            )
        )
        if admin_role is None:
            # Migrate legacy bootstrap role name if present.
            legacy = db.scalar(
                select(Role).where(Role.name == "Admin", Role.department_id.is_(None))
            )
            if legacy is not None:
                legacy.name = SUPERADMIN_ROLE_NAME
                legacy.description = "Global department-less platform administrator"
                db.commit()
                db.refresh(legacy)
                admin_role = legacy
            else:
                admin_role = Role(
                    name=SUPERADMIN_ROLE_NAME,
                    department_id=None,
                    description="Global department-less platform administrator",
                )
                db.add(admin_role)
                db.commit()
                db.refresh(admin_role)

        rbac_service.grant_permissions(db, admin_role.id, SUPERADMIN_PERMISSIONS)

        existing = db.scalar(
            select(User)
            .options(joinedload(User.department_rel), joinedload(User.role))
            .where(User.email == settings.bootstrap_admin_email.lower())
        )
        if existing is not None and not force:
            return existing

        if existing is not None and force:
            existing.hashed_password = hash_password(settings.bootstrap_admin_password)
            existing.full_name = settings.bootstrap_admin_full_name
            existing.department_id = None
            existing.role_id = admin_role.id
            existing.is_active = True
            db.commit()
            db.refresh(existing)
            return existing

        user = User(
            email=settings.bootstrap_admin_email.lower(),
            full_name=settings.bootstrap_admin_full_name,
            hashed_password=hash_password(settings.bootstrap_admin_password),
            department_id=None,
            role_id=admin_role.id,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    finally:
        db.close()
