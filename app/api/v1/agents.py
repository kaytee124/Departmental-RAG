"""POST /agents/{department}/query — PRD §20 (Phase 2: auth + live department check)."""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from app.agents.router import DepartmentRouter
from app.api.deps import (
    CurrentUser,
    DbSession,
    get_department_router,
    require_department,
)
from app.auth import rbac_service
from app.schemas.agent import AgentQueryRequest, AgentQueryResponse
from app.shared.exceptions import UnknownDepartmentError

router = APIRouter(prefix="/agents", tags=["agents"])

DepartmentRouterDep = Annotated[DepartmentRouter, Depends(get_department_router)]


@router.post(
    "/{department}/query",
    response_model=AgentQueryResponse,
    summary="Submit a user question to a department agent",
    description=(
        "Routes the query to the department Claude client (mock by default). "
        "The caller's JWT department must match the path.\n\n"
        "**Sample path:** `/agents/revenue_assurance/query`\n\n"
        '**Sample request:** `{"query":"Summarise GHIPSS BAT exceptions"}`\n\n'
        "**Sample response:** mock text with `claude_mocked: true` and empty `citations`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch"},
        404: {"description": "Unknown department"},
    },
)
def query_agent(
    department: str,
    body: AgentQueryRequest,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    dept_router: DepartmentRouterDep,
) -> AgentQueryResponse:
    require_department(department, user)
    permission_key = f"{department}.read"
    if not rbac_service.role_has_permission(db, user.role_id, permission_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing permission: {permission_key}",
        )
    request.state.permission_checked = permission_key
    request.state.department = department
    permissions = rbac_service.list_permission_keys_for_role(db, user.role_id)
    role_name = user.role.name if user.role else None
    try:
        result = dept_router.route(
            department,
            body.query,
            db=db,
            user_id=user.id,
            permissions=permissions,
            role_name=role_name,
            llm=body.llm,
            top_k=body.top_k,
        )
    except UnknownDepartmentError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Unknown department: {exc.department}",
        ) from exc
    request.state.claude_mocked = result.claude_mocked
    return result


@router.post(
    "/{department}/actions/send_email",
    summary="Stub tool action — live permission check seam (no real email sent)",
    description=(
        "Permission seam for live-revocation tests. Does not send mail.\n\n"
        "**Sample response:** "
        '`{"status":"accepted","action":"send_email","department":"finance"}`'
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing {department}.send_email"},
    },
)
def stub_send_email(
    department: str,
    request: Request,
    db: DbSession,
    user: CurrentUser,
) -> dict[str, str]:
    """Permission seam for live-revocation tests and future tool enforcement."""
    require_department(department, user)
    permission_key = f"{department}.send_email"
    if not rbac_service.role_has_permission(db, user.role_id, permission_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing permission: {permission_key}",
        )
    request.state.permission_checked = permission_key
    return {"status": "accepted", "action": "send_email", "department": department}
