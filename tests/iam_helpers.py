"""Helpers shared by IAM tests."""

from __future__ import annotations

from app.models.department import Department
from app.models.role import Role
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload


def department_by_key(db: Session, key: str) -> Department:
    dept = db.scalar(select(Department).where(Department.key == key))
    assert dept is not None, f"missing department {key}"
    return dept


def role_by_name_dept(db: Session, name: str, department_key: str | None) -> Role:
    stmt = select(Role).options(joinedload(Role.department_rel)).where(Role.name == name)
    if department_key is None:
        stmt = stmt.where(Role.department_id.is_(None))
    else:
        stmt = stmt.join(Department, Role.department_id == Department.id).where(
            Department.key == department_key
        )
    role = db.scalar(stmt)
    assert role is not None, f"missing role {name}/{department_key}"
    return role
