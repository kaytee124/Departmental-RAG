"""RA cashout reconciliation endpoints (brief §8).

Live RBAC gating per request:
- trigger run / list runs / get run / download the run's workbook:
  revenue_assurance.read OR revenue_assurance.analyze
  (anyone who may run a reconciliation may fetch its result; the department
  "generate" endpoint keeps the stricter generate_reports gate)
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import selectinload

from app.api.deps import (
    DbSession,
    get_app_settings,
    get_rag_service_dep,
    require_any_permission,
    require_department,
)
from app.auth import rbac_service
from app.core.config import Settings
from app.models.reconciliation import ReconciliationRun
from app.models.user import User
from app.rag.artifacts import store_narrative
from app.rag.output_intent import infer_output_kind
from app.rag.report_export import NarrativeCitation, NarrativeReport
from app.rag.service import AskLlm, RAGService
from app.revenue_assurance.ask_agent import answer_run_with_tools
from app.revenue_assurance.executor import RunExecutor, get_run_executor
from app.revenue_assurance.explain import RA_DEPARTMENT, ExplanationResult, explain_run
from app.revenue_assurance.flag_queries import (
    DEFAULT_LISTING_LIMIT,
    MAX_LISTING_LIMIT,
    detect_flag_intent,
    render_flag_listing,
    select_flag_records,
)
from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.report_download import (
    UnsafeReportPathError,
    resolve_report_file,
)
from app.revenue_assurance.runner import (
    RUN_STATUS_CANCELLED,
    RUN_STATUS_QUEUED,
    RUN_STATUS_RUNNING,
    DbCancelCheck,
    NoStagedFilesError,
    count_active_runs,
    create_run,
    perform_run,
    reap_stale_runs,
    resolve_staged_files,
    run_is_stale,
)
from app.revenue_assurance.schemas import RunOut, RunRequest
from app.schemas.agent import AskArtifactOut, Citation

router = APIRouter(prefix="/revenue-assurance/reconciliation", tags=["revenue-assurance"])

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_SAMPLE_PER_TYPE = 25
# Seconds a 429'd client should wait before retrying POST /run.
RUN_BACKLOG_RETRY_AFTER = 30

ReconReadUser = Annotated[
    User,
    Depends(require_any_permission("revenue_assurance.read", "revenue_assurance.analyze")),
]
AppSettings = Annotated[Settings, Depends(get_app_settings)]
RAGServiceDep = Annotated[RAGService, Depends(get_rag_service_dep)]
RunExecutorDep = Annotated[RunExecutor, Depends(get_run_executor)]


class RunAskRequest(BaseModel):
    query: str = Field(
        ...,
        min_length=1,
        description=(
            "Analyst question about this run (a flag, counterparty, or policy provision). "
            "Say 'as a PDF report' / 'as a Word document' to receive a narrative file."
        ),
    )
    sample_per_type: int = Field(
        default=5,
        ge=1,
        le=MAX_SAMPLE_PER_TYPE,
        description="Max flag rows per flag type included as structured context.",
    )
    llm: AskLlm | None = Field(
        default=None,
        description="Writer for tool-calling Ask: `ollama` or `claude`. Defaults to settings.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"query": "Why are there transactions missing in Interpay and what should I do?"},
                {"query": "Write up the control total mismatch as a PDF report."},
                {
                    "query": (
                        "Find identical transactions that exceeded 1000 and explain "
                        "what RA policy says about that."
                    ),
                    "llm": "claude",
                },
            ]
        }
    )


class RunExplainRequest(BaseModel):
    sample_per_type: int = Field(default=5, ge=1, le=MAX_SAMPLE_PER_TYPE)
    output_kind: Literal["text", "pdf", "docx"] = Field(
        default="text",
        description="Narrative format for the investigation write-up.",
    )

    model_config = ConfigDict(json_schema_extra={"examples": [{}, {"output_kind": "pdf"}]})


class RunExplanationOut(BaseModel):
    run_id: int
    department: str = RA_DEPARTMENT
    query: str | None = None
    response: str
    citations: list[Citation] = Field(default_factory=list)
    flag_types: list[str] = Field(default_factory=list)
    policy_hits: int
    model: str
    stop_reason: str | None = None
    claude_mocked: bool
    output_kind: Literal["text", "pdf", "docx"] = "text"
    artifact: AskArtifactOut | None = None
    answer_kind: Literal["policy", "data"] = Field(
        default="policy",
        description=(
            "`policy`: Claude explanation grounded in retrieved RA policy. "
            "`data`: deterministic listing of this run's flag records (no model call) — "
            "returned when the question asks which transactions were flagged."
        ),
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "run_id": 42,
                    "department": "revenue_assurance",
                    "query": None,
                    "response": (
                        "MISSING_IN_INTERPAY (3): the counterparty reports cashouts Interpay "
                        "does not. Per unmatched_transaction_handling.md Section 2.1, confirm "
                        "late posting within 1 business day..."
                    ),
                    "citations": [
                        {
                            "source": "unmatched_transaction_handling.md",
                            "snippet": "Section 2.1: Within 1 business day, confirm ...",
                        }
                    ],
                    "flag_types": ["MISSING_IN_INTERPAY", "AMOUNT_MISMATCH"],
                    "policy_hits": 6,
                    "model": "claude-mock-phase1",
                    "stop_reason": "end_turn",
                    "claude_mocked": True,
                    "output_kind": "text",
                    "artifact": None,
                }
            ]
        }
    )


def _ra_permissions(db: DbSession, user: User) -> list[str]:
    require_department(RA_DEPARTMENT, user)
    return rbac_service.list_permission_keys_for_role(db, user.role_id)


def _explanation_out(
    run: ReconciliationRun,
    result: ExplanationResult,
    *,
    settings: Settings,
    query: str | None,
    output_kind: str,
    title: str,
) -> RunExplanationOut:
    claude_mocked = settings.claude_client_mode == "mock"
    artifact: AskArtifactOut | None = None
    kind = output_kind
    if kind != "text" and result.grounded:
        stored = store_narrative(
            settings,
            department=RA_DEPARTMENT,
            report=NarrativeReport(
                title=title,
                department=RA_DEPARTMENT,
                question=query or "Investigation write-up for all flags in this run",
                body=result.answer,
                citations=[NarrativeCitation(s.source, s.snippet) for s in result.sources],
                model=result.model,
                extra_sections=[
                    (
                        "Run facts (Layer 1)",
                        f"Run {run.id} for {run.run_date} ({run.status}). "
                        f"Flag counts: {run.flags_summary or {}}",
                    )
                ],
            ),
            kind=kind,
            subfolder=f"runs/{run.id}",
            stem_hint=f"ra_run{run.id}_explanation",
        )
        artifact = AskArtifactOut(
            filename=stored.filename,
            content_type=stored.content_type,
            s3_path=stored.s3_path,
            download_url=stored.download_url,
        )
    elif kind != "text":
        kind = "text"
    return RunExplanationOut(
        run_id=run.id,
        query=query,
        response=result.answer,
        citations=[
            Citation(source=s.source, snippet=s.snippet, page=s.page, section=s.section)
            for s in result.sources
        ],
        flag_types=result.flag_types,
        policy_hits=result.policy_hits,
        model=result.model,
        stop_reason=result.stop_reason,
        claude_mocked=claude_mocked,
        output_kind=kind,  # type: ignore[arg-type]
        artifact=artifact,
    )


class RunFlagRecordOut(BaseModel):
    flag: str
    detail: str
    source: str | None = None
    key: str | None = None
    row_number: int | None = None
    amount: str | None = None
    remarks: str = ""


class RunFlagsOut(BaseModel):
    run_id: int
    total: int = Field(description="Matching stored records before `limit`/`offset`.")
    reported: int = Field(
        default=0,
        description=(
            "Flags of the requested type(s) the run raised (from `flags_summary`). "
            "Greater than `total` when the per-run record cap truncated storage; "
            "Sheet1 of the workbook always has every row."
        ),
    )
    limit: int
    offset: int
    flag_type: str | None = None
    source: str | None = None
    records: list[RunFlagRecordOut] = Field(default_factory=list)

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "run_id": 42,
                    "total": 1,
                    "reported": 1,
                    "limit": 50,
                    "offset": 0,
                    "flag_type": "DUPLICATE",
                    "source": None,
                    "records": [
                        {
                            "flag": "DUPLICATE",
                            "detail": "Key 9010 appears 2 times (rows 5, 6)",
                            "source": "interpush",
                            "key": "9010",
                            "row_number": 5,
                            "amount": "-10.00",
                            "remarks": "",
                        }
                    ],
                }
            ]
        }
    )


def _workbook_available(path: str | None) -> bool:
    """True only when the path exists under the configured recon output root."""
    if not path:
        return False
    try:
        resolve_report_file(path, output_root=get_app_settings().recon_output_dir)
    except (FileNotFoundError, UnsafeReportPathError):
        return False
    return True


def _run_out(run: ReconciliationRun) -> RunOut:
    return RunOut(
        id=run.id,
        run_date=run.run_date,
        run_type=run.run_type or "daily",
        report_kind=run.report_kind or "cashout",
        status=run.status,
        cancel_requested=bool(run.cancel_requested),
        trigger=run.trigger,
        flags_summary=run.flags_summary,
        totals=run.totals,
        error=run.error,
        report_available=_workbook_available(run.report_path),
        summary_report_available=_workbook_available(run.summary_report_path),
        status_report_available=_workbook_available(run.status_report_path),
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
    status_code=status.HTTP_202_ACCEPTED,
    summary="Start a reconciliation run from the incoming folder",
    description=(
        "Scans `RECON_INCOMING_DIR` for the given (or latest) business date, creates the "
        "run record and **returns immediately (202)** with `status: queued`. A bounded "
        "per-worker executor (`RECON_MAX_CONCURRENT_RUNS`) picks it up — `status: running` "
        "— and parses counterparties, matches Interpay and builds the CASHOUT RECON "
        "workbook (typically 1–5 minutes).\n\n"
        "### Client flow\n"
        "1. `POST /run` → `RunOut` with `id` and `status: queued`.\n"
        "2. Poll `GET /runs/{id}` every few seconds until `status` is `completed`, "
        "`failed` or `cancelled`.\n"
        "3. On `completed`, download the single workbook chosen via `report_kind`: "
        "`cashout` → `GET /runs/{id}/report`; `summary` → `GET /runs/{id}/reports/summary` "
        "(midnight→as_of); `status_update` → `GET /runs/{id}/reports/status-update` "
        "(full day). Flags always run; Sheet1 carries the same exception pastes. "
        "BP/BluPay cells are blank on OVA reports.\n"
        "4. To stop a run that is still `queued` or `running`, `POST /runs/{id}/cancel`.\n\n"
        'Send `"wait": true` to block until the run finishes and receive **201** with the '
        "final `RunOut` instead (legacy synchronous behaviour; a cancel from another "
        "client still applies).\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`.\n\n"
        '**Sample request:** `{"run_date":"2026-08-10"}` or `{}` for latest staged date; '
        'add `"run_type":"weekly"` for the weekly GHIPSS success-only rule; '
        'add `"report_kind":"status_update"` (or `summary` / `cashout`) to pick the '
        "single workbook for this run.\n\n"
        "**Errors:** `409` nothing staged; `429` backlog full — `RECON_MAX_QUEUED_RUNS` "
        "runs are already queued or running across the API (retry after `Retry-After` "
        "seconds); `500` run failed (only with `wait: true` — asynchronous failures are "
        "reported as `status: failed` + `error` on the run)."
    ),
    responses={
        202: {"description": "Run created and queued for the run executor", "model": RunOut},
        201: {"description": "`wait: true` — run finished", "model": RunOut},
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        409: {"description": "No staged files for the date"},
        429: {"description": "Too many runs queued or running; retry later"},
    },
)
def trigger_run(
    body: RunRequest,
    response: Response,
    db: DbSession,
    settings: AppSettings,
    user: ReconReadUser,
    executor: RunExecutorDep,
) -> RunOut:
    try:
        run_date, files = resolve_staged_files(settings, body.run_date)
    except NoStagedFilesError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc

    reap_stale_runs(db, settings)
    active = count_active_runs(db)
    if active >= settings.recon_max_queued_runs:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Too many reconciliation runs in progress ({active} queued or running); "
                f"try again in about {RUN_BACKLOG_RETRY_AFTER} seconds"
            ),
            headers={"Retry-After": str(RUN_BACKLOG_RETRY_AFTER)},
        )

    run = create_run(
        db,
        files=files,
        run_date=run_date,
        trigger="manual",
        triggered_by_user_id=user.id,
        run_type=body.run_type,
        report_kind=body.report_kind,
        status=RUN_STATUS_RUNNING if body.wait else RUN_STATUS_QUEUED,
    )

    if body.wait:
        try:
            perform_run(
                db,
                run,
                files=files,
                settings=settings,
                check_cancel=DbCancelCheck(run.id),
            )
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Reconciliation run failed: {exc}",
            ) from exc
        response.status_code = status.HTTP_201_CREATED
        return _run_out(_get_run(db, run.id))

    # Snapshot the row before handing it over so the client always sees `queued`,
    # however quickly the executor picks it up.
    accepted = _run_out(_get_run(db, run.id))
    executor.submit(run.id, files=files, settings=settings)
    return accepted


@router.post(
    "/runs/{run_id}/cancel",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Stop a running reconciliation",
    description=(
        "A `queued` run is cancelled on the spot (`status: cancelled`). A `running` run is "
        "marked `cancel_requested`; the engine checks the flag between work units (after "
        "each source parse, before each workbook sheet, every 2,000 rows) and ends the run "
        "with `status: cancelled` within a few seconds; any partial workbook is deleted. "
        "Keep polling `GET /runs/{id}` until the status changes. A `running` run whose "
        "worker has stopped reporting progress (no heartbeat for `RECON_RUN_STALE_SECONDS`) "
        "is marked `failed` instead (409 here; nothing is executing it).\n\n"
        "Idempotent while the run is `running`. Requires `revenue_assurance.read` or "
        "`revenue_assurance.analyze`.\n\n"
        "**Errors:** `404` unknown run; `409` the run already finished "
        "(`completed`, `failed` or `cancelled`)."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run not found"},
        409: {"description": "Run is not queued or running"},
    },
)
def cancel_run(run_id: int, db: DbSession, settings: AppSettings, user: ReconReadUser) -> RunOut:
    reap_stale_runs(db, settings)
    run = _get_run(db, run_id)
    reason = f"Cancelled by {user.email}"

    if run.status == RUN_STATUS_QUEUED:
        # Compare-and-set against the executor claiming the run at the same moment:
        # exactly one of them wins. If the executor did, fall through to the flag.
        cancelled = db.execute(
            update(ReconciliationRun)
            .where(ReconciliationRun.id == run_id, ReconciliationRun.status == RUN_STATUS_QUEUED)
            .values(
                status=RUN_STATUS_CANCELLED,
                cancel_requested=True,
                error=reason,
                completed_at=datetime.now(UTC),
            )
        ).rowcount
        db.commit()
        if cancelled:
            return _run_out(_get_run(db, run_id))
        run = _get_run(db, run_id)

    if run.status != RUN_STATUS_RUNNING:
        # Includes an orphaned run the reap above just turned into `failed`.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run {run_id} is already {run.status}; nothing to cancel",
        )
    if not run.cancel_requested:
        run.cancel_requested = True
        run.error = reason
        db.commit()
        db.refresh(run)
    return _run_out(run)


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
def list_runs(
    db: DbSession, settings: AppSettings, _user: ReconReadUser, limit: int = 50
) -> list[RunOut]:
    # Orphaned runs (worker died) self-heal to `failed` whenever someone looks.
    reap_stale_runs(db, settings)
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
def get_run(run_id: int, db: DbSession, settings: AppSettings, _user: ReconReadUser) -> RunOut:
    run = _get_run(db, run_id)
    if run_is_stale(run, settings):
        # Pollers watching an orphaned run see it settle as `failed` instead of spinning.
        reap_stale_runs(db, settings)
        run = _get_run(db, run_id)
    return _run_out(run)


@router.get(
    "/runs/{run_id}/report",
    summary="Download the CASHOUT RECON workbook",
    description=(
        "Returns the generated `.xlsx` for a completed run.\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`.\n\n"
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
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run or report file not found"},
    },
)
def download_report(
    run_id: int, db: DbSession, user: ReconReadUser, settings: AppSettings
) -> FileResponse:
    require_department(RA_DEPARTMENT, user)
    run = _get_run(db, run_id)
    _require_completed(run)
    return _xlsx_file(run.report_path, run_id, "CASHOUT RECON", settings=settings)


def _xlsx_file(
    path: str | None,
    run_id: int,
    label: str,
    *,
    settings: Settings | None = None,
) -> FileResponse:
    cfg = settings or get_app_settings()
    try:
        safe = resolve_report_file(path, output_root=cfg.recon_output_dir)
    except (FileNotFoundError, UnsafeReportPathError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"No {label} workbook available for run {run_id}",
        ) from None
    return FileResponse(
        safe,
        media_type=XLSX_MEDIA_TYPE,
        filename=safe.name,
    )


@router.get(
    "/runs/{run_id}/reports/summary",
    summary="Download the Merchant & OVA Summary workbook (midnight → as-of)",
    description=(
        "Rows with a transaction time from `run_date` 00:00 through report generation "
        "time. Opening balances are analyst inputs (0). The BP OVA mini-block carries "
        "template BLUPAY SUMIFS; the BP sheet stays headers-only until BluPay is staged.\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`.\n\n"
        "**Sample response:** binary `.xlsx` named like "
        "`MERCHANT_OVA_SUMMARY_10_08_2026_run42.xlsx`."
    ),
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                }
            },
            "description": "Merchant & OVA Summary workbook",
        },
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run or report file not found"},
    },
)
def download_summary_report(
    run_id: int, db: DbSession, user: ReconReadUser, settings: AppSettings
) -> FileResponse:
    require_department(RA_DEPARTMENT, user)
    run = _get_run(db, run_id)
    _require_completed(run)
    return _xlsx_file(run.summary_report_path, run_id, "Merchant & OVA Summary", settings=settings)


@router.get(
    "/runs/{run_id}/reports/status-update",
    summary="Download the Merchant & OVA Status-update workbook (full day)",
    description=(
        "Rows with a transaction time on `run_date` from 00:00 through 23:59:59. "
        "Same sheet set as the Summary workbook. Opening balances are analyst inputs "
        "(0). BP OVA uses template BLUPAY SUMIFS; BP sheet headers-only until staged.\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`.\n\n"
        "**Sample response:** binary `.xlsx` named like "
        "`MERCHANT_OVA_STATUS_10_08_2026_run42.xlsx`."
    ),
    responses={
        200: {
            "content": {
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": {
                    "schema": {"type": "string", "format": "binary"}
                }
            },
            "description": "Merchant & OVA Status-update workbook",
        },
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run or report file not found"},
    },
)
def download_status_update_report(
    run_id: int, db: DbSession, user: ReconReadUser, settings: AppSettings
) -> FileResponse:
    require_department(RA_DEPARTMENT, user)
    run = _get_run(db, run_id)
    _require_completed(run)
    return _xlsx_file(
        run.status_report_path, run_id, "Merchant & OVA Status update", settings=settings
    )


def _require_completed(run: ReconciliationRun) -> None:
    if run.status != "completed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Run {run.id} is {run.status}; a completed run is required",
        )


def load_run_for_user(
    db: DbSession, run_id: int, user: User, *, require_completed: bool = True
) -> tuple[ReconciliationRun, list[str]]:
    """Shared with `/assistant`: RA department + read/analyze permission (403), run
    exists (404) and — unless ``require_completed=False`` — is completed (409).
    Returns ``(run, permission_keys)``."""
    permissions = _ra_permissions(db, user)
    if not any(
        key in permissions for key in ("revenue_assurance.read", "revenue_assurance.analyze")
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing permission: revenue_assurance.read or revenue_assurance.analyze",
        )
    run = _get_run(db, run_id)
    if require_completed:
        _require_completed(run)
    return run, permissions


@router.get(
    "/runs/{run_id}/flags",
    response_model=RunFlagsOut,
    summary="List this run's individual flag records (Layer 1 output)",
    description=(
        "The engine's per-transaction flag records for a run: flag type, source export, "
        "join key, source row number, amount and detail — the same rows Sheet1 of the "
        "workbook pastes. Filter with `flag_type` (e.g. `DUPLICATE`) and/or `source` "
        "(e.g. `interpush`); page with `limit` (1–200) and `offset`.\n\n"
        "Requires `revenue_assurance.read` or `revenue_assurance.analyze`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Missing revenue_assurance.read/analyze"},
        404: {"description": "Run not found"},
        422: {"description": "Unknown flag_type"},
    },
)
def list_run_flags(
    run_id: int,
    db: DbSession,
    _user: ReconReadUser,
    flag_type: str | None = None,
    source: str | None = None,
    limit: int = DEFAULT_LISTING_LIMIT,
    offset: int = 0,
) -> RunFlagsOut:
    run = _get_run(db, run_id)
    flag_types: list[FlagType] | None = None
    if flag_type:
        try:
            flag_types = [FlagType(flag_type.strip().upper())]
        except ValueError as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Unknown flag_type {flag_type!r}; expected one of "
                f"{', '.join(f.value for f in FlagType)}",
            ) from exc
    limit = max(1, min(limit, MAX_LISTING_LIMIT))
    offset = max(0, offset)
    records = select_flag_records(run, flag_types=flag_types, source=source or None)
    page = records[offset : offset + limit]
    summary = {str(k): int(v) for k, v in (run.flags_summary or {}).items()}
    reported = (
        sum(summary.get(f.value, 0) for f in flag_types) if flag_types else sum(summary.values())
    )
    return RunFlagsOut(
        run_id=run.id,
        total=len(records),
        reported=reported,
        limit=limit,
        offset=offset,
        flag_type=flag_types[0].value if flag_types else None,
        source=source or None,
        records=[
            RunFlagRecordOut(
                flag=str(r.get("flag", "")),
                detail=str(r.get("detail", "")),
                source=r.get("source"),
                key=None if r.get("key") is None else str(r.get("key")),
                row_number=r.get("row_number"),
                amount=None if r.get("amount") is None else str(r.get("amount")),
                remarks=str(r.get("remarks") or ""),
            )
            for r in page
        ],
    )


@router.post(
    "/runs/{run_id}/explain",
    response_model=RunExplanationOut,
    summary="Layer 2 — explain this run's flags against RA policy (Claude + RAG)",
    description=(
        "### Phase 5 — policy-grounded investigation write-up\n\n"
        "1. Loads the completed run's **structured** Layer 1 output (flag counts, a bounded "
        "sample of flag rows per type, control totals). No raw ledger rows.\n"
        "2. Retrieves Revenue Assurance policy passages from the indexed Knowledge folder, "
        "one query per flag type present.\n"
        "3. Claude explains what was detected, what policy says (cited by filename), and "
        "the recommended next steps in review-priority order.\n\n"
        "Set `output_kind` to `pdf` or `docx` to also receive a narrative file via "
        "`artifact.download_url` (`GET /knowledge/revenue_assurance/artifacts/download`). "
        "The Excel workbook remains on **Generate** / `GET .../runs/{id}/report`.\n\n"
        "Requires JWT department `revenue_assurance` + `revenue_assurance.read` or `.analyze`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch or missing permission"},
        404: {"description": "Run not found"},
        409: {"description": "Run not completed"},
    },
)
def explain_run_flags(
    run_id: int,
    body: RunExplainRequest,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    rag: RAGServiceDep,
    user: ReconReadUser,
) -> RunExplanationOut:
    permissions = _ra_permissions(db, user)
    run = _get_run(db, run_id)
    _require_completed(run)
    request.state.department = RA_DEPARTMENT
    request.state.claude_mocked = settings.claude_client_mode == "mock"
    return explain_run_flags_for(
        rag,
        settings,
        run=run,
        user=user,
        permissions=permissions,
        sample_per_type=body.sample_per_type,
        output_kind=body.output_kind,
    )


def explain_run_flags_for(
    rag: RAGService,
    settings: Settings,
    *,
    run: ReconciliationRun,
    user: User,
    permissions: list[str],
    sample_per_type: int,
    output_kind: str,
) -> RunExplanationOut:
    """Batch Layer 2 write-up of every flag in a completed run (no analyst prompt)."""
    result = explain_run(
        rag,
        run,
        user_id=user.id,
        permissions=permissions,
        role_name=user.role.name if user.role else None,
        prompt=None,
        sample_per_type=sample_per_type,
    )
    return _explanation_out(
        run,
        result,
        settings=settings,
        query=None,
        output_kind=output_kind,
        title=f"Reconciliation Investigation Write-up - Run {run.id} ({run.run_date})",
    )


@router.post(
    "/runs/{run_id}/ask",
    response_model=RunExplanationOut,
    summary="Layer 2 — ask about this run (policy retrieved per prompt; text or PDF/DOCX)",
    description=(
        "### Phase 5 — analyst Q&A over a completed run\n\n"
        "The prompt drives policy retrieval: RA Knowledge passages relevant to the question "
        "(plus the flag types present) are retrieved **before** Claude answers, so the "
        "explanation is grounded in reconciliation SOPs and policies.\n\n"
        "**Data questions are answered from the run itself.** Asking which transactions "
        'were flagged (*"which transactions showed up as duplicated"*, *"list the rows '
        "missing in Interpay\"*) returns the engine's flag records as a table "
        "(`answer_kind: data`, no model call) instead of a policy explanation.\n\n"
        "**Output format is inferred from the wording.** Plain text by default; "
        '*"write this up as a PDF report"* → `output_kind: pdf` + `artifact`; '
        '*"as a Word document"* → `docx`.\n\n'
        "Requires JWT department `revenue_assurance` + `revenue_assurance.read` or `.analyze`."
    ),
    responses={
        401: {"description": "Not authenticated"},
        403: {"description": "Department mismatch or missing permission"},
        404: {"description": "Run not found"},
        409: {"description": "Run not completed"},
    },
)
def ask_about_run(
    run_id: int,
    body: RunAskRequest,
    request: Request,
    db: DbSession,
    settings: AppSettings,
    rag: RAGServiceDep,
    user: ReconReadUser,
) -> RunExplanationOut:
    permissions = _ra_permissions(db, user)
    run = _get_run(db, run_id)
    _require_completed(run)
    request.state.department = RA_DEPARTMENT
    # Data questions are answered from the run's flag records without the model.
    request.state.claude_mocked = (
        False if detect_flag_intent(body.query) else settings.claude_client_mode == "mock"
    )
    return answer_run_question(
        rag,
        settings,
        run=run,
        query=body.query,
        sample_per_type=body.sample_per_type,
        user=user,
        permissions=permissions,
        llm=body.llm,
    )


def answer_run_question(
    rag: RAGService,
    settings: Settings,
    *,
    run: ReconciliationRun,
    query: str,
    sample_per_type: int,
    user: User,
    permissions: list[str],
    llm: AskLlm | None = None,
) -> RunExplanationOut:
    """Layer 2 Q&A shared by `/runs/{id}/ask` and `/assistant` run conversations.

    The caller has already checked RA department/permission and that the run is
    completed. "Which transactions…" questions are answered from the run's own
    flag records (``answer_kind: data``, no model call); free-form questions use
    a bounded tool-calling agent (Claude or Ollama).
    """
    _ = sample_per_type  # retained for API compat; tools fetch their own samples
    intent = detect_flag_intent(query)
    if intent is not None:
        text, total = render_flag_listing(run, intent)
        flag_types = (
            [f.value for f in intent.flag_types]
            if intent.flag_types
            else sorted({str(r.get("flag")) for r in (run.flags or [])})
        )
        return RunExplanationOut(
            run_id=run.id,
            query=query,
            response=text,
            citations=[],
            flag_types=flag_types,
            policy_hits=0,
            model="layer1-flags",
            stop_reason="end_turn" if total else "no_matches",
            claude_mocked=False,
            output_kind="text",
            artifact=None,
            answer_kind="data",
        )

    result = answer_run_with_tools(
        rag,
        run,
        query=query,
        user_id=user.id,
        permissions=permissions,
        role_name=user.role.name if user.role else None,
        llm=llm,
        output_root=settings.recon_output_dir,
    )
    out = _explanation_out(
        run,
        result,
        settings=settings,
        query=query,
        output_kind=infer_output_kind(query),
        title=f"Reconciliation Analysis - Run {run.id} ({run.run_date})",
    )
    # Prefer writer-aware mock flag: Ollama is never "claude mocked".
    selected = llm or rag.ask_llm_default
    if selected == "ollama":
        out.claude_mocked = False
    return out
