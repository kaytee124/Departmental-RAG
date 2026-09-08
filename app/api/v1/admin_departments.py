"""Admin department management endpoints."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, status

from app.api.deps import CurrentUser, DbSession, require_permission
from app.auth import department_service
from app.core.config import get_settings
from app.models.department import Department
from app.schemas.departments import DepartmentCreate, DepartmentOut, DepartmentUpdate

logger = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth/admin/departments", tags=["admin-departments"])


def _documents_root() -> Path:
    return Path(get_settings().rag_documents_root)


@router.post(
    "",
    response_model=DepartmentOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("admin.departments.manage"))],
    summary="Create a department",
    description=(
        "Requires `admin.departments.manage`.\n\n"
        "Creates the department row, seeds `{key}.read` / `{key}.write` permissions, "
        "optional User/Manager roles, and Knowledge/Working/Temporary folders when "
        "`rag_enabled` is true."
    ),
    responses={
        400: {"description": "Invalid key or already exists"},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing admin.departments.manage"},
    },
)
def create_department(body: DepartmentCreate, db: DbSession, admin: CurrentUser) -> Department:
    try:
        dept = department_service.create_department(
            db,
            key=body.key,
            display_name=body.display_name,
            description=body.description,
            rag_enabled=body.rag_enabled,
            documents_root=_documents_root(),
            seed_roles=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    logger.info(
        "admin department created",
        extra={
            "admin_user_id": admin.id,
            "department_id": dept.id,
            "department_key": dept.key,
        },
    )
    return dept


@router.get(
    "",
    response_model=list[DepartmentOut],
    dependencies=[Depends(require_permission("admin.departments.manage"))],
    summary="List departments",
)
def list_departments(db: DbSession) -> list[Department]:
    return department_service.list_departments(db, active_only=False)


@router.patch(
    "/{department_id}",
    response_model=DepartmentOut,
    dependencies=[Depends(require_permission("admin.departments.manage"))],
    summary="Update a department",
    description="Patch display_name, description, is_active, and/or rag_enabled.",
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Forbidden"},
        404: {"description": "Department not found"},
    },
)
def update_department(
    department_id: int,
    body: DepartmentUpdate,
    db: DbSession,
    admin: CurrentUser,
) -> Department:
    dept = db.get(Department, department_id)
    if dept is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")

    updated = department_service.update_department(
        db,
        dept,
        display_name=body.display_name,
        description=body.description,
        is_active=body.is_active,
        rag_enabled=body.rag_enabled,
        documents_root=_documents_root(),
    )
    logger.info(
        "admin department updated",
        extra={
            "admin_user_id": admin.id,
            "department_id": updated.id,
            "department_key": updated.key,
            "is_active": updated.is_active,
            "rag_enabled": updated.rag_enabled,
        },
    )
    return updated
