"""Run orchestration: staged files -> parse -> match -> line items -> report -> DB.

Used by both the manual API trigger and the folder watcher's auto-run. A source
with no staged file is treated as 0 transactions — it never blocks the run, so
a partial folder dump (e.g. missing GHIPSS or Voda) still yields the single
report with every sheet in place. Structured audit logs are emitted for run
start/end and per flag type (PRD §16 auditability).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.reconciliation import ReconciliationFile, ReconciliationRun
from app.revenue_assurance.flags import FlagRecord, FlagType
from app.revenue_assurance.ingestion.source_detector import scan_incoming
from app.revenue_assurance.matching import engine as matching_engine
from app.revenue_assurance.matching.internal_transfer_rules import apply_internal_rules
from app.revenue_assurance.parsers import parse_counterparty_source, parse_interpay
from app.revenue_assurance.recon_lines import ReconLines, compute_recon_lines
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.schemas import (
    COUNTERPARTY_SOURCES,
    InterpayRow,
    SourceKey,
    SourceMatchOutcome,
)

logger = logging.getLogger("app.revenue_assurance.recon")

RUN_STATUS_RUNNING = "running"
RUN_STATUS_COMPLETED = "completed"
RUN_STATUS_FAILED = "failed"


class NoStagedFilesError(Exception):
    """No usable source files were found for the requested date."""


@dataclass
class ReconciliationResult:
    interpay_rows: list[InterpayRow]
    outcomes: dict[SourceKey, SourceMatchOutcome]
    flags: list[FlagRecord]
    lines: ReconLines
    row_counts: dict[str, dict[str, int]]


def _flags_summary(flags: list[FlagRecord]) -> dict[str, int]:
    summary = {flag_type.value: 0 for flag_type in FlagType}
    for record in flags:
        summary[record.flag.value] += 1
    return summary


def _totals_json(result: ReconciliationResult) -> dict[str, Any]:
    return {
        # Keys are the template's own cell coordinates on "Reconciliation ".
        "reconciliation": {cell: float(value) for cell, value in result.lines.cells().items()},
        "row_counts": result.row_counts,
    }


def reconcile_files(files: dict[SourceKey, Path], settings: Settings) -> ReconciliationResult:
    """Pure reconciliation pass over the staged files (no DB, no report I/O)."""
    interpay_path = files.get(SourceKey.INTERPAY)
    interpay_rows = parse_interpay(interpay_path) if interpay_path else []
    by_trans_id, by_ref = matching_engine.build_interpay_indexes(interpay_rows)

    outcomes: dict[SourceKey, SourceMatchOutcome] = {}
    all_flags: list[FlagRecord] = []
    row_counts: dict[str, dict[str, int]] = {
        SourceKey.INTERPAY.value: {"total": len(interpay_rows), "internal": 0}
    }

    for source in COUNTERPARTY_SOURCES:
        path = files.get(source)
        rows = parse_counterparty_source(source, path) if path else []
        apply_internal_rules(rows, settings)
        outcome = matching_engine.match_source(source, rows, by_trans_id, by_ref)
        outcomes[source] = outcome
        all_flags.extend(outcome.flags)
        row_counts[source.value] = {
            "total": len(rows),
            "internal": sum(1 for row in rows if row.internal),
        }

    ova_map = settings.recon_ova_source_map()
    all_flags.extend(
        matching_engine.missing_in_counterparty_flags(interpay_rows, outcomes, ova_map)
    )

    lines, line_flags = compute_recon_lines(interpay_rows, outcomes, ova_map)
    all_flags.extend(line_flags)

    return ReconciliationResult(
        interpay_rows=interpay_rows,
        outcomes=outcomes,
        flags=all_flags,
        lines=lines,
        row_counts=row_counts,
    )


def execute_run(
    db: Session,
    *,
    files: dict[SourceKey, Path],
    run_date: date,
    trigger: str,
    triggered_by_user_id: int | None,
    settings: Settings,
) -> ReconciliationRun:
    run = ReconciliationRun(
        run_date=run_date,
        status=RUN_STATUS_RUNNING,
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

    logger.info(
        "reconciliation run started",
        extra={
            "run_id": run.id,
            "run_date": str(run_date),
            "trigger": trigger,
            "user_id": triggered_by_user_id,
            "sources": sorted(source.value for source in files),
        },
    )

    try:
        result = reconcile_files(files, settings)
        output_dir = Path(settings.recon_output_dir)
        report_path = output_dir / f"CASHOUT_RECON_{run_date:%d_%m_%Y}_run{run.id}.xlsx"
        build_report(
            report_path,
            run_date=run_date,
            interpay_rows=result.interpay_rows,
            outcomes=result.outcomes,
            lines=result.lines,
            flags=result.flags,
        )
    except Exception as exc:
        run.status = RUN_STATUS_FAILED
        run.error = str(exc)
        run.completed_at = datetime.now(UTC)
        db.commit()
        logger.exception(
            "reconciliation run failed",
            extra={"run_id": run.id, "run_date": str(run_date), "trigger": trigger},
        )
        raise

    run.status = RUN_STATUS_COMPLETED
    run.flags_summary = _flags_summary(result.flags)
    run.totals = _totals_json(result)
    run.report_path = str(report_path)
    run.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(run)

    for flag_type, count in run.flags_summary.items():
        if count:
            logger.info(
                "reconciliation flag",
                extra={"run_id": run.id, "flag": flag_type, "count": count},
            )
    logger.info(
        "reconciliation run completed",
        extra={
            "run_id": run.id,
            "run_date": str(run_date),
            "trigger": trigger,
            "report_path": str(report_path),
        },
    )
    return run


def run_for_date(
    db: Session,
    *,
    run_date: date | None,
    trigger: str,
    triggered_by_user_id: int | None,
    settings: Settings,
) -> ReconciliationRun:
    """Manual-trigger entry point: scan the incoming folder and reconcile a date."""
    staged = scan_incoming(Path(settings.recon_incoming_dir), settings.recon_filename_pattern_map())
    if not staged:
        raise NoStagedFilesError("No source files staged in the incoming folder")
    effective_date = run_date if run_date is not None else max(staged)
    files = staged.get(effective_date)
    if not files:
        raise NoStagedFilesError(f"No source files staged for {effective_date}")
    return execute_run(
        db,
        files=files,
        run_date=effective_date,
        trigger=trigger,
        triggered_by_user_id=triggered_by_user_id,
        settings=settings,
    )
