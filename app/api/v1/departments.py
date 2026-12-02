"""Department-scoped Generate facade (finance + RA)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import (
    CurrentUser,
    DbSession,
    get_app_settings,
    require_department,
)
from app.auth import rbac_service
from app.core.config import Settings
from app.core.constants import Department
from app.models.reconciliation import ReconciliationRun
from app.revenue_assurance.runner import NoStagedFilesError, run_for_date
from app.revenue_assurance.schemas import RUN_TYPE_DAILY, RunType

router = APIRouter(prefix="/departments", tags=["departments"])

AppSettings = Annotated[Settings, Depends(get_app_settings)]

GENERATE_DEPARTMENTS = frozenset({Department.FINANCE.value, Department.REVENUE_ASSURANCE.value})


class DepartmentGenerateRequest(BaseModel):
    run_date: date | None = Field(
        default=None,
        description="Business date for RA reconciliation (omit for latest staged date).",
    )
    run_type: RunType = Field(
        default=RUN_TYPE_DAILY,
        description="`daily` (default) or `weekly` (GHIPSS success-only rule).",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"run_date": "2026-08-10"},
                {"run_date": "2026-10-30", "run_type": "weekly"},
                {},
            ]
        },
    )


class GenerateReportOut(BaseModel):
    department: str
    run_id: int
    status: str
    report_available: bool
    report_download_path: str | None = Field(
        description="Path to download the workbook (RA). Null when no file yet.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "department": "revenue_assurance",
                    "run_id": 42,
                    "status": "completed",
                    "report_available": True,
                    "report_download_path": "/revenue-assurance/reconciliation/runs/42/report",
                }
            ]
        }
    )


def _get_run(db: DbSession, run_id: int) -> ReconciliationRun:
    run = db.scalar(
        select(ReconciliationRun)
        .options(selectinload(ReconciliationRun.files))
        .where(ReconciliationRun.id == run_id)
    )
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reconciliation run {run_id} not found",
        )
    return run


@router.post(
    "/{department}/generate",
    response_model=GenerateReportOut,
    summary="Generate report (Finance / Revenue Assurance only)",
    description=(
        "### Frontend: wire the **Generate** button here\n\n"
        "Only available for `finance` and `revenue_assurance`.\n\n"
        "- **revenue_assurance** — runs the cashout reconciliation engine and returns "
        "`report_download_path` pointing at "
        "`GET /revenue-assurance/reconciliation/runs/{id}/report`.\n"
        "- **finance** — returns **501** until a finance report generator exists.\n"
        "- Other departments — **404**.\n\n"
        "Requires matching JWT department and `{department}.generate_reports`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch or missing generate_reports"},
        404: {"description": "Generate not available for this department"},
        409: {"description": "RA: no staged files for the date"},
        501: {"description": "Finance report generation not implemented"},
    },
)
def generate_department_report(
    department: str,
    body: DepartmentGenerateRequest,
    request: Request,
    user: CurrentUser,
    db: DbSession,
    settings: AppSettings,
) -> GenerateReportOut:
    if department not in GENERATE_DEPARTMENTS:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Generate is not available for department: {department}",
        )

    require_department(department, user)
    permission_key = f"{department}.generate_reports"
    if not rbac_service.role_has_permission(db, user.role_id, permission_key):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Missing permission: {permission_key}",
        )
    request.state.permission_checked = permission_key
    request.state.department = department

    if department == Department.FINANCE.value:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Finance report generation is not implemented yet",
        )

    # revenue_assurance
    try:
        run = run_for_date(
            db,
            run_date=body.run_date,
            trigger="manual",
            triggered_by_user_id=user.id,
            settings=settings,
            run_type=body.run_type,
        )
    except NoStagedFilesError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Reconciliation run failed: {exc}",
        ) from exc

    loaded = _get_run(db, run.id)
    available = bool(loaded.report_path and Path(loaded.report_path).is_file())
    return GenerateReportOut(
        department=department,
        run_id=loaded.id,
        status=loaded.status,
        report_available=available,
        report_download_path=(
            f"/revenue-assurance/reconciliation/runs/{loaded.id}/report" if available else None
        ),
    )
