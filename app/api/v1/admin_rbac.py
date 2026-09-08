"""Admin role and permission management endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import CurrentUser, DbSession, require_permission
from app.auth import rbac_service
from app.auth.permission_templates import get_template
from app.schemas.rbac import (
    ApplyTemplateRequest,
    GrantPermissionsRequest,
    PermissionOut,
    RoleCreate,
    RoleOut,
)

logger = logging.getLogger("app.auth")
router = APIRouter(prefix="/auth/admin", tags=["admin-rbac"])


def _role_out(role) -> RoleOut:
    return RoleOut(
        id=role.id,
        name=role.name,
        department_id=role.department_id,
        department=role.department_key,
        description=role.description,
        permissions=rbac_service.role_to_out_permissions(role),
    )


def _log_grants(admin_user_id: int, role_id: int, newly_granted_keys: list[str]) -> None:
    """One audit log line per newly granted permission key."""
    for key in newly_granted_keys:
        logger.info(
            "admin permission granted",
            extra={
                "admin_user_id": admin_user_id,
                "role_id": role_id,
                "permission_key": key,
            },
        )


@router.post(
    "/roles",
    response_model=RoleOut,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="Create a role",
    description=(
        "Requires `admin.roles.manage`.\n\n"
        '**Sample request:** `{"name":"Analyst","department_id":2}`\n\n'
        "**Sample response:** `RoleOut` with empty `permissions` until grants are applied."
    ),
    responses={401: {"description": "Not authenticated"}, 403: {"description": "Forbidden"}},
)
def create_role(body: RoleCreate, db: DbSession, admin: CurrentUser) -> RoleOut:
    if body.department_id is not None:
        from app.models.department import Department

        dept_row = db.get(Department, body.department_id)
        if dept_row is None or not dept_row.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown or inactive department_id: {body.department_id}",
            )

    role = rbac_service.create_role(
        db,
        name=body.name,
        department_id=body.department_id,
        description=body.description,
    )
    logger.info(
        "admin role created",
        extra={
            "admin_user_id": admin.id,
            "role_id": role.id,
            "role_name": role.name,
            "department_id": role.department_id,
        },
    )
    # Reload with department relationship for department_key
    refreshed = rbac_service.get_role(db, role.id)
    assert refreshed is not None
    return _role_out(refreshed)


@router.get(
    "/roles",
    response_model=list[RoleOut],
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="List roles",
    description="Optional `department` filter (path key). **Sample response:** list of `RoleOut`.",
)
def list_roles(
    db: DbSession,
    department: str | None = Query(default=None, description="Filter by department path key"),
) -> list[RoleOut]:
    roles = rbac_service.list_roles(db, department_key=department)
    return [_role_out(role) for role in roles]


@router.get(
    "/permissions",
    response_model=list[PermissionOut],
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="List permission catalog",
    description='**Sample response:** `[{ "id": 21, "key": "revenue_assurance.read", ... }]`.',
)
def list_permissions(db: DbSession) -> list[PermissionOut]:
    return [
        PermissionOut(id=p.id, key=p.key, description=p.description)
        for p in rbac_service.list_permissions(db)
    ]


@router.post(
    "/roles/{role_id}/permissions",
    response_model=RoleOut,
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="Grant permissions to a role",
    description=(
        '**Sample request:** `{"permission_keys":["revenue_assurance.read"]}`. '
        "Idempotent for keys already present."
    ),
)
def grant_permissions(
    role_id: int,
    body: GrantPermissionsRequest,
    db: DbSession,
    admin: CurrentUser,
) -> RoleOut:
    try:
        role, newly_granted = rbac_service.grant_permissions(db, role_id, body.permission_keys)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    _log_grants(admin.id, role_id, newly_granted)
    return _role_out(role)


@router.post(
    "/roles/{role_id}/apply-template",
    response_model=RoleOut,
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="Apply a named permission template to a role",
    description=(
        '**Sample request:** `{"template":"revenue_assurance_fullaccess"}`. '
        "Department on the template must match the role."
    ),
)
def apply_template(
    role_id: int,
    body: ApplyTemplateRequest,
    db: DbSession,
    admin: CurrentUser,
) -> RoleOut:
    role = rbac_service.get_role(db, role_id)
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Role not found")

    template = get_template(body.template)
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown permission template: {body.template}",
        )

    if template["department"] != role.department_key:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Template '{body.template}' is for department "
                f"'{template['department']}', but role is "
                f"'{role.department_key}'"
            ),
        )

    try:
        updated, newly_granted = rbac_service.grant_permissions(
            db, role_id, template["permissions"]
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    _log_grants(admin.id, role_id, newly_granted)
    return _role_out(updated)


@router.delete(
    "/roles/{role_id}/permissions/{permission_key}",
    response_model=RoleOut,
    dependencies=[Depends(require_permission("admin.roles.manage"))],
    summary="Revoke one permission from a role",
    description="**Sample path:** `/auth/admin/roles/12/permissions/revenue_assurance.read`",
)
def revoke_permission(
    role_id: int,
    permission_key: str,
    db: DbSession,
    admin: CurrentUser,
) -> RoleOut:
    try:
        role = rbac_service.revoke_permission(db, role_id, permission_key)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    logger.info(
        "admin permission revoked",
        extra={
            "admin_user_id": admin.id,
            "role_id": role_id,
            "permission_key": permission_key,
        },
    )
    return _role_out(role)
