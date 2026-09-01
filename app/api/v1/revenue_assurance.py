"""RA cashout reconciliation endpoints (brief §8).

Live RBAC gating per request:
- trigger run / list runs / get run: revenue_assurance.read OR revenue_assurance.analyze
- download report workbook: revenue_assurance.generate_reports
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.api.deps import DbSession, get_app_settings, require_any_permission, require_permission
from app.core.config import Settings
from app.models.reconciliation import ReconciliationRun
from app.models.user import User
from app.revenue_assurance.runner import NoStagedFilesError, run_for_date
from app.revenue_assurance.schemas import RunOut, RunRequest

router = APIRouter(prefix="/revenue-assurance/reconciliation", tags=["revenue-assurance"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ReconReadUser = Annotated[
    User,
    Depends(require_any_permission("revenue_assurance.read", "revenue_assurance.analyze")),
]
ReconReportUser = Annotated[User, Depends(require_permission("revenue_assurance.generate_reports"))]
AppSettings = Annotated[Settings, Depends(get_app_settings)]


def _run_out(run: ReconciliationRun) -> RunOut:
    return RunOut(
        id=run.id,
        run_date=run.run_date,
        status=run.status,
        trigger=run.trigger,
        flags_summary=run.flags_summary,
        totals=run.totals,
        error=run.error,
        report_available=bool(run.report_path and Path(run.report_path).is_file()),
        created_at=run.created_at,
        completed_at=run.completed_at,
        files=[
            {
                "source_key": file.source_key,
                "original_filename": file.original_filename,
                "business_date": file.business_date,
            }
            for file in run.files
        ],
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
    "/run",
    response_model=RunOut,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger a reconciliation run from the incoming folder",
    description=(
        "Scans `RECON_INCOMING_DIR` for the given (or latest) business date, parses "
        "counterparties, matches Interpay, builds the CASHOUT RECON workbook, and "
        "persists a run record.\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`.\n\n"
        '**Sample request:** `{"run_date":"2026-08-10"}` or `{}` for latest staged date.\n\n'
        "**Sample response:** completed `RunOut` with `flags_summary`, "
        "`totals.reconciliation`, and `report_available: true`.\n\n"
        "**Errors:** `409` nothing staged; `500` run failed."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        409: {"description": "No staged files for the date"},
    },
)
def trigger_run(
    body: RunRequest,
    db: DbSession,
    settings: AppSettings,
    user: ReconReadUser,
) -> RunOut:
    try:
        run = run_for_date(
            db,
            run_date=body.run_date,
            trigger="manual",
            triggered_by_user_id=user.id,
            settings=settings,
        )
    except NoStagedFilesError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Reconciliation run failed: {exc}",
        ) from exc
    return _run_out(_get_run(db, run.id))


@router.get(
    "/runs",
    response_model=list[RunOut],
    summary="List recent reconciliation runs",
    description=(
        "Newest first. Query `limit` (1–200, default 50).\n\n"
        "**Sample response:** array of `RunOut` objects."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
    },
)
def list_runs(db: DbSession, _user: ReconReadUser, limit: int = 50) -> list[RunOut]:
    runs = db.scalars(
        select(ReconciliationRun)
        .options(selectinload(ReconciliationRun.files))
        .order_by(ReconciliationRun.id.desc())
        .limit(min(max(limit, 1), 200))
    ).all()
    return [_run_out(run) for run in runs]


@router.get(
    "/runs/{run_id}",
    response_model=RunOut,
    summary="Get one reconciliation run",
    description="**Sample response:** single `RunOut` including `files[]`.",
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run not found"},
    },
)
def get_run(run_id: int, db: DbSession, _user: ReconReadUser) -> RunOut:
    return _run_out(_get_run(db, run_id))


@router.get(
    "/runs/{run_id}/report",
    summary="Download the CASHOUT RECON workbook",
    description=(
        "Returns the generated `.xlsx` for a completed run.\n\n"
        "Requires `revenue_assurance.generate_reports`.\n\n"
        "**Sample response:** binary "
        "`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet` "
        "with filename like `CASHOUT_RECON_10_08_2026_run42.xlsx`."
    ),
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                }
            },
            "description": "Reconciliation workbook",
        },
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.generate_reports"},
        404: {"description": "Run or report file not found"},
    },
)
def download_report(run_id: int, db: DbSession, _user: ReconReportUser) -> FileResponse:
    run = _get_run(db, run_id)
    if not run.report_path or not Path(run.report_path).is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No report workbook available for run {run_id}",
        )
    return FileResponse(
        run.report_path,
        media_type=XLSX_MEDIA_TYPE,
        filename=Path(run.report_path).name,
    )
