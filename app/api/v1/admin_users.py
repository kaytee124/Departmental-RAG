"""Admin user provisioning endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.api.deps import CurrentUser, DbSession, require_permission
from app.auth.bootstrap import SUPERADMIN_ROLE_NAME
from app.core.security import hash_password
from app.models.department import Department
from app.models.role import Role
from app.models.user import User
from app.schemas.auth import UserCreate, UserOut, UserUpdate

logger = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth/admin/users", tags=["admin-users"])


def _user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        department_id=user.department_id,
        department=user.department_key,
        role_id=user.role_id,
        is_active=user.is_active,
    )


def _load_user(db, user_id: int) -> User | None:
    return db.scalar(
        select(User)
        .options(joinedload(User.department_rel), joinedload(User.role))
        .where(User.id == user_id)
    )


def _assert_not_superadmin_assignment(role: Role) -> None:
    if role.department_id is None and role.name == SUPERADMIN_ROLE_NAME:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot assign Superadmin role via user admin API; use bootstrap",
        )


@router.post(
    "",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("admin.users.create"))],
    summary="Create a user",
    description=(
        "Requires `admin.users.create`.\n\n"
        "**Sample request:** see `UserCreate` schema example "
        "(email, full_name, password, department_id, role_id).\n\n"
        "**Sample response:** `UserOut` with new `id` and `is_active: true`.\n\n"
        "**Errors:** `400` inactive/unknown department or Superadmin role; "
        "`404` role; `409` email taken."
    ),
    responses={
        400: {"description": "Invalid department or Superadmin assignment"},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing admin.users.create"},
        404: {"description": "Role not found"},
        409: {"description": "Email already registered"},
    },
)
def create_user(body: UserCreate, db: DbSession, admin: CurrentUser) -> UserOut:
    dept = db.get(Department, body.department_id)
    if dept is None or not dept.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown or inactive department_id: {body.department_id}",
        )
    role = db.get(Role, body.role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
    _assert_not_superadmin_assignment(role)
    if role.department_id is not None and role.department_id != dept.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="role_id department does not match department_id",
        )

    existing = db.scalar(select(User).where(User.email == body.email.lower()))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email already registered",
        )

    user = User(
        email=body.email.lower(),
        full_name=body.full_name,
        hashed_password=hash_password(body.password),
        department_id=dept.id,
        role_id=body.role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    loaded = _load_user(db, user.id)
    assert loaded is not None
    logger.info(
        "admin user created",
        extra={
            "admin_user_id": admin.id,
            "created_user_id": loaded.id,
            "department_id": loaded.department_id,
            "role_id": loaded.role_id,
        },
    )
    return _user_out(loaded)


@router.patch(
    "/{user_id}",
    response_model=UserOut,
    dependencies=[Depends(require_permission("admin.users.create"))],
    summary="Update a user",
    description=(
        "Patch `is_active`, `role_id`, and/or `department_id`.\n\n"
        '**Sample request:** `{"is_active":false}`\n\n'
        "**Sample response:** updated `UserOut`."
    ),
    responses={
        400: {"description": "Invalid department or Superadmin assignment"},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing admin.users.create"},
        404: {"description": "User or role not found"},
    },
)
def update_user(
    user_id: int,
    body: UserUpdate,
    db: DbSession,
    admin: CurrentUser,
) -> UserOut:
    user = _load_user(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if body.department_id is not None:
        dept = db.get(Department, body.department_id)
        if dept is None or not dept.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown or inactive department_id: {body.department_id}",
            )
        user.department_id = dept.id

    if body.role_id is not None:
        role = db.get(Role, body.role_id)
        if role is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
        _assert_not_superadmin_assignment(role)
        target_dept_id = (
            body.department_id if body.department_id is not None else user.department_id
        )
        if role.department_id is not None and role.department_id != target_dept_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="role_id department does not match user department",
            )
        user.role_id = body.role_id

    if body.is_active is not None:
        user.is_active = body.is_active

    db.commit()
    loaded = _load_user(db, user.id)
    assert loaded is not None
    logger.info(
        "admin user updated",
        extra={
            "admin_user_id": admin.id,
            "updated_user_id": loaded.id,
            "is_active": loaded.is_active,
        },
    )
    return _user_out(loaded)
