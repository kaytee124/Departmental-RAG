"""Run orchestration: staged files -> parse -> match -> line items -> report -> DB.

Used by both the manual API trigger and the folder watcher's auto-run. A source
with no staged file is treated as 0 transactions — it never blocks the run, so
a partial folder dump (e.g. missing GHIPSS or Voda) still yields the single
report with every sheet in place. Structured audit logs are emitted for run
start/end and per flag type (PRD §16 auditability).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.session import SessionLocal
from app.models.reconciliation import ReconciliationFile, ReconciliationRun
from app.revenue_assurance.date_coverage import coverage_warnings
from app.revenue_assurance.flags import FlagRecord, FlagType
from app.revenue_assurance.ingestion.source_detector import scan_incoming
from app.revenue_assurance.matching import engine as matching_engine
from app.revenue_assurance.matching.internal_transfer_rules import apply_internal_rules
from app.revenue_assurance.ova_summary_builder import (
    build_merchant_ova_report,
    ova_status_filename,
    ova_summary_filename,
)
from app.revenue_assurance.parsers import parse_counterparty_source, parse_interpay
from app.revenue_assurance.recon_lines import ReconLines, compute_recon_lines
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.schemas import (
    COUNTERPARTY_SOURCES,
    REPORT_KIND_CASHOUT,
    REPORT_KIND_STATUS_UPDATE,
    REPORT_KIND_SUMMARY,
    RUN_TYPE_DAILY,
    RUN_TYPE_WEEKLY,
    InterpayRow,
    ReportKind,
    RunType,
    SourceKey,
    SourceMatchOutcome,
)

logger = logging.getLogger("app.revenue_assurance.recon")

RUN_STATUS_QUEUED = "queued"
RUN_STATUS_RUNNING = "running"
RUN_STATUS_COMPLETED = "completed"
RUN_STATUS_FAILED = "failed"
RUN_STATUS_CANCELLED = "cancelled"
TERMINAL_RUN_STATUSES = frozenset({RUN_STATUS_COMPLETED, RUN_STATUS_FAILED, RUN_STATUS_CANCELLED})
# Runs that still count against the backlog cap (RECON_MAX_QUEUED_RUNS).
ACTIVE_RUN_STATUSES = frozenset({RUN_STATUS_QUEUED, RUN_STATUS_RUNNING})

# Upper bound on individual flag records stored on the run row (JSON column).
MAX_PERSISTED_FLAGS = 5000

# Minimum seconds between two DB reads of the cancel flag.
CANCEL_POLL_SECONDS = 2.0
# Interval of the executor's independent heartbeat thread (see RunHeartbeat).
HEARTBEAT_SECONDS = 15.0


class NoStagedFilesError(Exception):
    """No usable source files were found for the requested date."""


class RunCancelledError(Exception):
    """Raised from a cancel checkpoint once ``cancel_requested`` has been set."""


# Called between work units; raises RunCancelledError to stop the run.
CancelCheck = Callable[[], None]


def _never_cancel() -> None:
    return None


class DbCancelCheck:
    """Cancel checkpoint backed by ``reconciliation_runs.cancel_requested``.

    The API runs several worker processes, so the flag lives in the database
    rather than in memory. Each check opens a short-lived session, but at most
    once every ``CANCEL_POLL_SECONDS`` so hot loops stay cheap. The same round
    trip stamps ``heartbeat_at`` so a run whose worker died can be told apart
    from one that is still working (see ``reap_stale_runs``).
    """

    def __init__(self, run_id: int, *, interval: float = CANCEL_POLL_SECONDS) -> None:
        self.run_id = run_id
        self.interval = interval
        self._last_checked = 0.0

    def __call__(self) -> None:
        now = time.monotonic()
        if now - self._last_checked < self.interval:
            return
        self._last_checked = now
        try:
            db = SessionLocal()
            try:
                requested = db.execute(
                    update(ReconciliationRun)
                    .where(ReconciliationRun.id == self.run_id)
                    .values(heartbeat_at=datetime.now(UTC))
                    .returning(ReconciliationRun.cancel_requested)
                ).scalar_one_or_none()
                db.commit()
            finally:
                db.close()
        except SQLAlchemyError:
            # A transient database problem (pool exhausted during a login burst,
            # brief outage) must not fail minutes of reconciliation work; the next
            # checkpoint re-checks and the heartbeat thread keeps the run alive.
            logger.warning(
                "cancel checkpoint skipped: database unavailable",
                extra={"run_id": self.run_id},
                exc_info=True,
            )
            return
        if requested:
            raise RunCancelledError("Cancelled on request")


class RunHeartbeat:
    """Daemon thread that stamps ``heartbeat_at`` every ``interval`` seconds.

    The cancel checkpoint also stamps it, but a single engine step (parsing a
    large export under CPU contention) can run for minutes between checkpoints,
    which would look like a lost worker to ``reap_stale_runs``. This keeps the
    heartbeat flowing for as long as the thread executing the run is alive.
    """

    def __init__(self, run_id: int, *, interval: float = HEARTBEAT_SECONDS) -> None:
        self.run_id = run_id
        self.interval = interval
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._loop, name=f"recon-heartbeat-{run_id}", daemon=True
        )

    def _beat(self) -> None:
        db = SessionLocal()
        try:
            db.execute(
                update(ReconciliationRun)
                .where(
                    ReconciliationRun.id == self.run_id,
                    ReconciliationRun.status == RUN_STATUS_RUNNING,
                )
                .values(heartbeat_at=datetime.now(UTC))
            )
            db.commit()
        finally:
            db.close()

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._beat()
            except Exception:  # noqa: BLE001 — a missed beat is not fatal
                logger.warning("run heartbeat failed", extra={"run_id": self.run_id})

    def __enter__(self) -> RunHeartbeat:
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


def run_is_stale(
    run: ReconciliationRun, settings: Settings, *, now: datetime | None = None
) -> bool:
    """True when a ``running`` row has not heartbeat within ``RECON_RUN_STALE_SECONDS``."""
    if run.status != RUN_STATUS_RUNNING:
        return False
    now = now or datetime.now(UTC)
    last = run.heartbeat_at or run.created_at
    return last < now - timedelta(seconds=settings.recon_run_stale_seconds)


def reap_stale_runs(db: Session, settings: Settings) -> list[int]:
    """Mark orphaned runs ``failed`` and return their ids.

    A ``running`` run whose heartbeat (or creation, if it never checked in) is
    older than ``RECON_RUN_STALE_SECONDS`` has no worker behind it any more —
    the process was killed or the task was lost. A ``queued`` run older than
    ``RECON_QUEUED_STALE_SECONDS`` sat in an in-memory queue that no longer
    exists. Both would otherwise show as active forever and block the backlog cap.
    Cheap enough (indexed status column, usually zero rows) to call on every
    trigger / cancel / read of runs.
    """
    now = datetime.now(UTC)
    running_cutoff = now - timedelta(seconds=settings.recon_run_stale_seconds)
    queued_cutoff = now - timedelta(seconds=settings.recon_queued_stale_seconds)

    lost_running = (
        db.execute(
            update(ReconciliationRun)
            .where(
                ReconciliationRun.status == RUN_STATUS_RUNNING,
                func.coalesce(ReconciliationRun.heartbeat_at, ReconciliationRun.created_at)
                < running_cutoff,
            )
            .values(
                status=RUN_STATUS_FAILED,
                error=(
                    f"Worker lost: no progress for more than {settings.recon_run_stale_seconds} s"
                ),
                completed_at=now,
            )
            .returning(ReconciliationRun.id)
        )
        .scalars()
        .all()
    )
    lost_queued = (
        db.execute(
            update(ReconciliationRun)
            .where(
                ReconciliationRun.status == RUN_STATUS_QUEUED,
                ReconciliationRun.created_at < queued_cutoff,
            )
            .values(
                status=RUN_STATUS_FAILED,
                error=(
                    "Never started: queued for more than "
                    f"{settings.recon_queued_stale_seconds} s (API restarted?)"
                ),
                completed_at=now,
            )
            .returning(ReconciliationRun.id)
        )
        .scalars()
        .all()
    )
    db.commit()
    reaped = sorted([*lost_running, *lost_queued])
    if reaped:
        logger.warning(
            "reconciliation runs reaped",
            extra={"run_ids": reaped, "running": len(lost_running), "queued": len(lost_queued)},
        )
    return reaped


def count_active_runs(db: Session) -> int:
    """Queued + running runs across every worker (the backlog the cap applies to)."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(ReconciliationRun)
            .where(ReconciliationRun.status.in_(ACTIVE_RUN_STATUSES))
        )
        or 0
    )


def mark_run_failed(run_id: int, message: str) -> bool:
    """Best-effort: fail a still-active run from a fresh session (never raises)."""
    try:
        db = SessionLocal()
    except Exception:  # noqa: BLE001 — nothing left to do without a session
        logger.exception("could not open a session to fail run", extra={"run_id": run_id})
        return False
    try:
        changed = db.execute(
            update(ReconciliationRun)
            .where(
                ReconciliationRun.id == run_id,
                ReconciliationRun.status.in_(ACTIVE_RUN_STATUSES),
            )
            .values(status=RUN_STATUS_FAILED, error=message, completed_at=datetime.now(UTC))
        ).rowcount
        db.commit()
        return bool(changed)
    except Exception:  # noqa: BLE001
        logger.exception("could not mark run failed", extra={"run_id": run_id})
        return False
    finally:
        db.close()


@dataclass
class ReconciliationResult:
    interpay_rows: list[InterpayRow]
    outcomes: dict[SourceKey, SourceMatchOutcome]
    flags: list[FlagRecord]
    lines: ReconLines
    row_counts: dict[str, dict[str, int]]
    # Human-readable notes (e.g. an export whose dates do not cover the run date).
    warnings: list[str] = field(default_factory=list)


def _flags_summary(flags: list[FlagRecord]) -> dict[str, int]:
    summary = {flag_type.value: 0 for flag_type in FlagType}
    for record in flags:
        summary[record.flag.value] += 1
    return summary


def persisted_flags(flags: list[FlagRecord], limit: int = MAX_PERSISTED_FLAGS) -> list[dict]:
    """Flag records to store on the run row, rarest flag type first.

    A multi-day Interpush export can raise tens of thousands of
    MISSING_IN_INTERPAY flags; if those filled the cap, the handful of
    DUPLICATE / CONFLICT_AT_GATEWAY records the analyst actually asks about
    would never be stored. Ordering by type frequency (stable within a type)
    keeps every small category complete and lets the biggest one absorb the cut.
    """
    counts = _flags_summary(flags)
    ordered = sorted(enumerate(flags), key=lambda item: (counts[item[1].flag.value], item[0]))
    return [record.to_dict() for _, record in ordered[:limit]]


def _totals_json(result: ReconciliationResult) -> dict[str, Any]:
    totals: dict[str, Any] = {
        # Keys are the template's own cell coordinates on "Reconciliation ".
        "reconciliation": {cell: float(value) for cell, value in result.lines.cells().items()},
        "row_counts": result.row_counts,
    }
    if result.warnings:
        totals["warnings"] = list(result.warnings)
    return totals


def reconcile_files(
    files: dict[SourceKey, Path],
    settings: Settings,
    *,
    weekly: bool = False,
    run_date: date | None = None,
    check_cancel: CancelCheck | None = None,
) -> ReconciliationResult:
    """Pure reconciliation pass over the staged files (no DB, no report I/O).

    ``weekly`` switches on the weekly GHIPSS rule (success only; CONFLICT AT
    GATEWAY rows are filed on Sheet1 rather than counted). When ``run_date`` is
    given, each export's transaction dates are checked against it and any file
    that does not cover the run date is reported in ``warnings``. ``check_cancel``
    is called after each parse/match step.
    """
    check = check_cancel or _never_cancel
    interpay_path = files.get(SourceKey.INTERPAY)
    interpay_rows = parse_interpay(interpay_path) if interpay_path else []
    check()
    by_trans_id, by_ref = matching_engine.build_interpay_indexes(interpay_rows)

    outcomes: dict[SourceKey, SourceMatchOutcome] = {}
    all_flags: list[FlagRecord] = []
    row_counts: dict[str, dict[str, int]] = {
        SourceKey.INTERPAY.value: {"total": len(interpay_rows), "internal": 0}
    }
    parsed_rows: dict[SourceKey, list] = {}

    for source in COUNTERPARTY_SOURCES:
        path = files.get(source)
        rows = parse_counterparty_source(source, path) if path else []
        parsed_rows[source] = rows
        apply_internal_rules(rows, settings)
        outcome = matching_engine.match_source(source, rows, by_trans_id, by_ref)
        outcomes[source] = outcome
        all_flags.extend(outcome.flags)
        row_counts[source.value] = {
            "total": len(rows),
            "internal": sum(1 for row in rows if row.internal),
        }
        check()

    ova_map = settings.recon_ova_source_map()
    all_flags.extend(
        matching_engine.missing_in_counterparty_flags(interpay_rows, outcomes, ova_map)
    )

    lines, line_flags = compute_recon_lines(interpay_rows, outcomes, ova_map, weekly=weekly)
    all_flags.extend(line_flags)

    warnings = coverage_warnings(run_date, interpay_rows, parsed_rows) if run_date else []

    return ReconciliationResult(
        interpay_rows=interpay_rows,
        outcomes=outcomes,
        flags=all_flags,
        lines=lines,
        row_counts=row_counts,
        warnings=warnings,
    )


def create_run(
    db: Session,
    *,
    files: dict[SourceKey, Path],
    run_date: date,
    trigger: str,
    triggered_by_user_id: int | None,
    run_type: RunType = RUN_TYPE_DAILY,
    report_kind: ReportKind = REPORT_KIND_CASHOUT,
    status: str = RUN_STATUS_RUNNING,
) -> ReconciliationRun:
    """Persist the run row and its staged files, then commit.

    Separated from the heavy work so an API caller can hand the run id back to the
    client immediately and continue in the background (see ``perform_run``). Callers
    that hand the run to the executor create it as ``queued``; synchronous callers
    keep the default ``running``.
    """
    run = ReconciliationRun(
        run_date=run_date,
        run_type=run_type,
        report_kind=report_kind,
        status=status,
        trigger=trigger,
        triggered_by_user_id=triggered_by_user_id,
    )
    db.add(run)
    db.flush()
    for source, path in sorted(files.items()):
        db.add(
            ReconciliationFile(
                run_id=run.id,
                source_key=source.value,
                path=str(path),
                original_filename=path.name,
                business_date=run_date,
            )
        )
    db.commit()
    db.refresh(run)

    logger.info(
        "reconciliation run started",
        extra={
            "run_id": run.id,
            "run_date": str(run_date),
            "run_type": run_type,
            "report_kind": report_kind,
            "trigger": trigger,
            "user_id": triggered_by_user_id,
            "sources": sorted(source.value for source in files),
        },
    )
    return run


def perform_run(
    db: Session,
    run: ReconciliationRun,
    *,
    files: dict[SourceKey, Path],
    settings: Settings,
    check_cancel: CancelCheck | None = None,
) -> ReconciliationRun:
    """Do the reconciliation for an already-created run and finalise its row.

    ``check_cancel`` is invoked between work units; raising ``RunCancelledError``
    from it ends the run with status ``cancelled`` (partial workbook removed).
    Other exceptions mark the run ``failed`` and are re-raised.
    """
    run_date = run.run_date
    run_type: RunType = run.run_type or RUN_TYPE_DAILY  # type: ignore[assignment]
    report_kind: ReportKind = run.report_kind or REPORT_KIND_CASHOUT  # type: ignore[assignment]
    weekly = run_type == RUN_TYPE_WEEKLY
    check = check_cancel or _never_cancel
    output_dir = Path(settings.recon_output_dir)
    report_path = output_dir / report_filename(run_date, run.id, run_type)
    summary_path = output_dir / ova_summary_filename(run_date, run.id)
    status_path = output_dir / ova_status_filename(run_date, run.id)
    written_path = (
        report_path
        if report_kind == REPORT_KIND_CASHOUT
        else summary_path
        if report_kind == REPORT_KIND_SUMMARY
        else status_path
    )

    def _unlink_partial() -> None:
        report_path.unlink(missing_ok=True)
        summary_path.unlink(missing_ok=True)
        status_path.unlink(missing_ok=True)

    # Everything the engine needs is in local variables now. End the session's
    # transaction so its connection goes back to the pool for the minutes of CPU
    # work ahead instead of sitting "idle in transaction"; the row is re-read
    # when the result is written.
    db.commit()

    ova_warnings: list[str] = []
    try:
        check()
        result = reconcile_files(
            files, settings, weekly=weekly, run_date=run_date, check_cancel=check
        )
        check()
        if report_kind == REPORT_KIND_CASHOUT:
            build_report(
                report_path,
                run_date=run_date,
                interpay_rows=result.interpay_rows,
                outcomes=result.outcomes,
                lines=result.lines,
                flags=result.flags,
                weekly=weekly,
                check_cancel=check,
            )
        else:
            ova_kind = (
                REPORT_KIND_SUMMARY
                if report_kind == REPORT_KIND_SUMMARY
                else REPORT_KIND_STATUS_UPDATE
            )
            ova_path = summary_path if ova_kind == REPORT_KIND_SUMMARY else status_path
            ova_warnings = build_merchant_ova_report(
                ova_path,
                kind=ova_kind,
                run_date=run_date,
                as_of=datetime.now(),
                interpay_rows=result.interpay_rows,
                outcomes=result.outcomes,
                flags=result.flags,
                lines=result.lines,
                check_cancel=check,
            )
    except RunCancelledError as exc:
        _unlink_partial()
        db.refresh(run)  # pick up "Cancelled by <user>" written by the cancel endpoint
        run.status = RUN_STATUS_CANCELLED
        run.error = run.error or str(exc) or "Cancelled"
        run.completed_at = datetime.now(UTC)
        db.commit()
        db.refresh(run)
        logger.info(
            "reconciliation run cancelled",
            extra={"run_id": run.id, "run_date": str(run_date), "trigger": run.trigger},
        )
        return run
    except Exception as exc:
        _unlink_partial()
        run.status = RUN_STATUS_FAILED
        run.error = str(exc)
        run.completed_at = datetime.now(UTC)
        db.commit()
        logger.exception(
            "reconciliation run failed",
            extra={"run_id": run.id, "run_date": str(run_date), "trigger": run.trigger},
        )
        raise

    run.status = RUN_STATUS_COMPLETED
    run.error = None  # clears a stale-run verdict the reaper may have written meanwhile
    run.flags_summary = _flags_summary(result.flags)
    run.flags = persisted_flags(result.flags)
    totals = _totals_json(result)
    if ova_warnings:
        warnings = list(totals.get("warnings") or [])
        warnings.extend(ova_warnings)
        totals["warnings"] = warnings
    run.totals = totals
    run.report_path = str(report_path) if report_kind == REPORT_KIND_CASHOUT else None
    run.summary_report_path = str(summary_path) if report_kind == REPORT_KIND_SUMMARY else None
    run.status_report_path = str(status_path) if report_kind == REPORT_KIND_STATUS_UPDATE else None
    run.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(run)

    for flag_type, count in run.flags_summary.items():
        if count:
            logger.info(
                "reconciliation flag",
                extra={"run_id": run.id, "flag": flag_type, "count": count},
            )
    for warning in result.warnings:
        logger.warning(
            "reconciliation source coverage",
            extra={"run_id": run.id, "run_date": str(run_date), "detail": warning},
        )
    logger.info(
        "reconciliation run completed",
        extra={
            "run_id": run.id,
            "run_date": str(run_date),
            "trigger": run.trigger,
            "report_kind": report_kind,
            "report_path": str(written_path),
        },
    )
    return run


def claim_run(db: Session, run_id: int) -> bool:
    """Atomically move a ``queued`` run to ``running``.

    Returns False when the run was cancelled or removed while it waited, or when
    another worker already claimed it, so the executor skips it. The
    compare-and-set makes a cancel or a second worker racing with the pickup land
    on exactly one outcome — which is what lets any worker pick up any queued run.
    """
    claimed = db.execute(
        update(ReconciliationRun)
        .where(
            ReconciliationRun.id == run_id,
            ReconciliationRun.status == RUN_STATUS_QUEUED,
        )
        .values(status=RUN_STATUS_RUNNING, heartbeat_at=datetime.now(UTC))
    ).rowcount
    db.commit()
    return bool(claimed)


def files_for_run(db: Session, run_id: int) -> dict[SourceKey, Path]:
    """The staged files recorded for a run (what ``create_run`` persisted)."""
    rows = db.scalars(select(ReconciliationFile).where(ReconciliationFile.run_id == run_id)).all()
    return {SourceKey(row.source_key): Path(row.path) for row in rows}


def next_queued_run(exclude: set[int]) -> tuple[int, dict[SourceKey, Path]] | None:
    """Oldest ``queued`` run not in ``exclude`` with its files, or None.

    Used by every worker's executor to pick up runs another worker accepted, so
    the queue is effectively shared across the API instead of pinned to whichever
    worker happened to answer the trigger. Never raises: a database hiccup just
    means nothing is picked up this time.
    """
    try:
        with SessionLocal() as db:
            stmt = (
                select(ReconciliationRun.id)
                .where(ReconciliationRun.status == RUN_STATUS_QUEUED)
                .order_by(ReconciliationRun.created_at, ReconciliationRun.id)
                .limit(1)
            )
            if exclude:
                stmt = stmt.where(ReconciliationRun.id.not_in(exclude))
            run_id = db.scalar(stmt)
            if run_id is None:
                return None
            files = files_for_run(db, run_id)
            db.rollback()
            return run_id, files
    except SQLAlchemyError:
        logger.warning("queued run lookup skipped (database unavailable)", exc_info=True)
        return None


def perform_run_by_id(
    run_id: int,
    *,
    files: dict[SourceKey, Path],
    settings: Settings,
) -> None:
    """Executor entry point: own DB session, DB-polled cancellation, never raises.

    Engine failures are recorded on the run row by ``perform_run``. Anything that
    goes wrong around it (no pooled connection, lost database, run row gone) is
    logged and, where possible, recorded as ``failed`` from a fresh session so the
    run can never be left ``running`` with nobody executing it.
    """
    try:
        db = SessionLocal()
    except Exception as exc:  # noqa: BLE001
        logger.exception("reconciliation run could not start", extra={"run_id": run_id})
        mark_run_failed(run_id, f"Run could not start: {exc}")
        return
    try:
        if not claim_run(db, run_id):
            logger.info(
                "reconciliation run skipped (cancelled before start)", extra={"run_id": run_id}
            )
            return
        run = db.get(ReconciliationRun, run_id)
        if run is None:
            logger.error("reconciliation run vanished before start", extra={"run_id": run_id})
            return
        try:
            with RunHeartbeat(run_id):
                perform_run(
                    db,
                    run,
                    files=files,
                    settings=settings,
                    check_cancel=DbCancelCheck(run_id),
                )
        except Exception as exc:  # noqa: BLE001 — logged by perform_run
            # perform_run normally records the failure itself; this only bites when
            # that write failed too (lost connection), so the row cannot stay active.
            mark_run_failed(run_id, f"Run failed: {exc}")
            return
    except Exception as exc:  # noqa: BLE001 — nobody awaits this; the row is the record
        # Failures before the engine ran, e.g. a pool timeout while claiming the row.
        logger.exception("reconciliation run aborted", extra={"run_id": run_id})
        mark_run_failed(run_id, f"Run aborted: {exc}")
    finally:
        db.close()


def execute_run(
    db: Session,
    *,
    files: dict[SourceKey, Path],
    run_date: date,
    trigger: str,
    triggered_by_user_id: int | None,
    settings: Settings,
    run_type: RunType = RUN_TYPE_DAILY,
    report_kind: ReportKind = REPORT_KIND_CASHOUT,
    check_cancel: CancelCheck | None = None,
) -> ReconciliationRun:
    """Create and perform a run synchronously (watcher, chat and department generate)."""
    run = create_run(
        db,
        files=files,
        run_date=run_date,
        trigger=trigger,
        triggered_by_user_id=triggered_by_user_id,
        run_type=run_type,
        report_kind=report_kind,
    )
    return perform_run(
        db,
        run,
        files=files,
        settings=settings,
        check_cancel=check_cancel or DbCancelCheck(run.id),
    )


def report_filename(run_date: date, run_id: int, run_type: RunType = RUN_TYPE_DAILY) -> str:
    tag = "CASHOUT_RECON_WEEKLY" if run_type == RUN_TYPE_WEEKLY else "CASHOUT_RECON"
    return f"{tag}_{run_date:%d_%m_%Y}_run{run_id}.xlsx"


def resolve_staged_files(
    settings: Settings, run_date: date | None
) -> tuple[date, dict[SourceKey, Path]]:
    """Scan the incoming folder and pick the files for ``run_date`` (or the latest date)."""
    staged = scan_incoming(Path(settings.recon_incoming_dir), settings.recon_filename_pattern_map())
    if not staged:
        raise NoStagedFilesError("No source files staged in the incoming folder")
    effective_date = run_date if run_date is not None else max(staged)
    files = staged.get(effective_date)
    if not files:
        available = ", ".join(str(day) for day in sorted(staged, reverse=True))
        raise NoStagedFilesError(
            f"No source files staged for {effective_date}; staged dates: {available}"
        )
    return effective_date, files


def run_for_date(
    db: Session,
    *,
    run_date: date | None,
    trigger: str,
    triggered_by_user_id: int | None,
    settings: Settings,
    run_type: RunType = RUN_TYPE_DAILY,
    report_kind: ReportKind = REPORT_KIND_CASHOUT,
) -> ReconciliationRun:
    """Manual-trigger entry point: scan the incoming folder and reconcile a date."""
    effective_date, files = resolve_staged_files(settings, run_date)
    return execute_run(
        db,
        files=files,
        run_date=effective_date,
        trigger=trigger,
        triggered_by_user_id=triggered_by_user_id,
        settings=settings,
        run_type=run_type,
        report_kind=report_kind,
    )
