"""Department lookup and provisioning (IAM + Knowledge side effects)."""

from __future__ import annotations

import re
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.department import Department
from app.models.permission import Permission
from app.models.role import Role
from app.rag.ingestion.indexer import ensure_knowledge_tree

_KEY_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")

# Standard permission keys created when a department is provisioned.
STANDARD_DEPT_PERMISSION_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("read", "Read department agent / knowledge"),
    ("write", "Write / mutate department resources"),
)


def validate_department_key(key: str) -> str:
    normalized = key.strip().lower()
    if not _KEY_RE.match(normalized):
        raise ValueError(
            "Department key must be lowercase alphanumeric/underscore, "
            "start with a letter, length 2–63"
        )
    return normalized


def get_department_by_key(db: Session, key: str) -> Department | None:
    return db.scalar(select(Department).where(Department.key == key))


def get_active_department_by_key(db: Session, key: str) -> Department | None:
    return db.scalar(
        select(Department).where(Department.key == key, Department.is_active.is_(True))
    )


def list_departments(db: Session, *, active_only: bool = False) -> list[Department]:
    stmt = select(Department).order_by(Department.key)
    if active_only:
        stmt = stmt.where(Department.is_active.is_(True))
    return list(db.scalars(stmt).all())


def list_active_department_keys(db: Session) -> set[str]:
    rows = db.scalars(select(Department.key).where(Department.is_active.is_(True))).all()
    return set(rows)


def list_rag_enabled_department_keys(db: Session, *, active_only: bool = True) -> set[str]:
    stmt = select(Department.key).where(Department.rag_enabled.is_(True))
    if active_only:
        stmt = stmt.where(Department.is_active.is_(True))
    return set(db.scalars(stmt).all())


def ensure_standard_permissions(db: Session, department_key: str) -> list[str]:
    """Insert `{key}.read` / `{key}.write` if missing. Returns keys ensured."""
    ensured: list[str] = []
    for suffix, description in STANDARD_DEPT_PERMISSION_SUFFIXES:
        key = f"{department_key}.{suffix}"
        existing = db.scalar(select(Permission).where(Permission.key == key))
        if existing is None:
            db.add(Permission(key=key, description=description))
            ensured.append(key)
        else:
            ensured.append(key)
    db.flush()
    return ensured


def seed_starter_roles(db: Session, department: Department) -> list[Role]:
    """Create empty User/Manager roles for a department when missing."""
    created: list[Role] = []
    for name in ("User", "Manager"):
        existing = db.scalar(
            select(Role).where(Role.name == name, Role.department_id == department.id)
        )
        if existing is None:
            role = Role(
                name=name,
                department_id=department.id,
                description=f"Seeded {name} role for {department.key}",
            )
            db.add(role)
            created.append(role)
    db.flush()
    return created


def create_department(
    db: Session,
    *,
    key: str,
    display_name: str,
    description: str | None = None,
    rag_enabled: bool = True,
    documents_root: Path | None = None,
    seed_roles: bool = True,
) -> Department:
    key = validate_department_key(key)
    if get_department_by_key(db, key) is not None:
        raise ValueError(f"Department already exists: {key}")

    dept = Department(
        key=key,
        display_name=display_name.strip(),
        description=description,
        is_active=True,
        rag_enabled=rag_enabled,
    )
    db.add(dept)
    db.flush()

    ensure_standard_permissions(db, key)
    if seed_roles:
        seed_starter_roles(db, dept)

    if documents_root is not None and rag_enabled:
        ensure_knowledge_tree(documents_root, {key})

    db.commit()
    db.refresh(dept)
    return dept


def update_department(
    db: Session,
    department: Department,
    *,
    display_name: str | None = None,
    description: str | None = None,
    is_active: bool | None = None,
    rag_enabled: bool | None = None,
    documents_root: Path | None = None,
) -> Department:
    if display_name is not None:
        department.display_name = display_name.strip()
    if description is not None:
        department.description = description
    if is_active is not None:
        department.is_active = is_active
    if rag_enabled is not None:
        department.rag_enabled = rag_enabled
        if rag_enabled and documents_root is not None:
            ensure_knowledge_tree(documents_root, {department.key})
            ensure_standard_permissions(db, department.key)

    db.commit()
    db.refresh(department)
    return department
