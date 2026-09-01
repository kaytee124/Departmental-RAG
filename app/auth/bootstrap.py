"""Bootstrap Admin role + first admin user (shared by script and tests)."""

from __future__ import annotations

from sqlalchemy import select

from app.auth import rbac_service
from app.core.config import get_settings
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.role import Role
from app.models.user import User

ADMIN_PERMISSIONS = ["admin.users.create", "admin.roles.manage"]


def bootstrap_admin(*, force: bool = False) -> User:
    settings = get_settings()
    db = SessionLocal()
    try:
        admin_role = db.scalar(select(Role).where(Role.name == "Admin", Role.department.is_(None)))
        if admin_role is None:
            admin_role = Role(
                name="Admin",
                department=None,
                description="Global administrator role (bootstrap)",
            )
            db.add(admin_role)
            db.commit()
            db.refresh(admin_role)
            rbac_service.grant_permissions(db, admin_role.id, ADMIN_PERMISSIONS)

        existing = db.scalar(
            select(User).where(User.email == settings.bootstrap_admin_email.lower())
        )
        if existing is not None and not force:
            return existing

        if existing is not None and force:
            existing.hashed_password = hash_password(settings.bootstrap_admin_password)
            existing.full_name = settings.bootstrap_admin_full_name
            existing.department = settings.bootstrap_admin_department
            existing.role_id = admin_role.id
            existing.is_active = True
            db.commit()
            db.refresh(existing)
            return existing

        user = User(
            email=settings.bootstrap_admin_email.lower(),
            full_name=settings.bootstrap_admin_full_name,
            hashed_password=hash_password(settings.bootstrap_admin_password),
            department=settings.bootstrap_admin_department,
            role_id=admin_role.id,
            is_active=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        return user
    finally:
        db.close()
