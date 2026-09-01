"""Admin user provisioning endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select

from app.api.deps import CurrentUser, DbSession, require_permission
from app.core.constants import KNOWN_DEPARTMENTS
from app.core.security import hash_password
from app.models.role import Role
from app.models.user import User
from app.schemas.auth import UserCreate, UserOut, UserUpdate

logger = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth/admin/users", tags=["admin-users"])


@router.post(
    "",
    response_model=UserOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("admin.users.create"))],
    summary="Create a user",
    description=(
        "Requires `admin.users.create`.\n\n"
        "**Sample request:** see `UserCreate` schema example "
        "(email, full_name, password, department, role_id).\n\n"
        "**Sample response:** `UserOut` with new `id` and `is_active: true`.\n\n"
        "**Errors:** `400` unknown department; `404` role; `409` email taken."
    ),
    responses={
        400: {"description": "Unknown department"},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing admin.users.create"},
        404: {"description": "Role not found"},
        409: {"description": "Email already registered"},
    },
)
def create_user(body: UserCreate, db: DbSession, admin: CurrentUser) -> User:
    if body.department not in KNOWN_DEPARTMENTS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown department: {body.department}",
        )
    role = db.get(Role, body.role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")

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
        department=body.department,
        role_id=body.role_id,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    logger.info(
        "admin user created",
        extra={
            "admin_user_id": admin.id,
            "created_user_id": user.id,
            "department": user.department,
            "role_id": user.role_id,
        },
    )
    return user


@router.patch(
    "/{user_id}",
    response_model=UserOut,
    dependencies=[Depends(require_permission("admin.users.create"))],
    summary="Update a user",
    description=(
        "Patch `is_active`, `role_id`, and/or `department`.\n\n"
        '**Sample request:** `{"is_active":false}`\n\n'
        "**Sample response:** updated `UserOut`."
    ),
    responses={
        400: {"description": "Unknown department"},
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
) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    if body.department is not None:
        if body.department not in KNOWN_DEPARTMENTS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown department: {body.department}",
            )
        user.department = body.department
    if body.role_id is not None:
        if db.get(Role, body.role_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")
        user.role_id = body.role_id
    if body.is_active is not None:
        user.is_active = body.is_active

    db.commit()
    db.refresh(user)
    logger.info(
        "admin user updated",
        extra={
            "admin_user_id": admin.id,
            "updated_user_id": user.id,
            "is_active": user.is_active,
        },
    )
    return user
