"""Cancellation checkpoints in the reconciliation engine (no DB, no HTTP).

``reconcile_files`` and ``build_report`` take a ``check_cancel`` callable and
must stop as soon as it raises ``RunCancelledError``; ``perform_run`` turns
that into a ``cancelled`` run row with no workbook left behind.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.revenue_assurance import report_builder
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.runner import (
    RUN_STATUS_CANCELLED,
    RUN_STATUS_FAILED,
    RUN_STATUS_RUNNING,
    RunCancelledError,
    perform_run,
    reconcile_files,
)
from app.revenue_assurance.schemas import SourceKey

from tests.fixtures.reconciliation.builders import write_fixture_set

RUN_DATE = date(2026, 8, 10)


class CancelAfter:
    """Raise on the N-th checkpoint; count how many checkpoints were reached."""

    def __init__(self, after: int) -> None:
        self.after = after
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1
        if self.calls >= self.after:
            raise RunCancelledError("Cancelled on request")


@pytest.fixture
def staged(tmp_path: Path) -> dict[SourceKey, Path]:
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    return {SourceKey(key): path for key, path in write_fixture_set(incoming).items()}


class FakeSession:
    """Just enough of a SQLAlchemy session for ``perform_run``'s bookkeeping."""

    def __init__(self) -> None:
        self.commits = 0

    def commit(self) -> None:
        self.commits += 1

    def refresh(self, _obj) -> None:
        return None


def _run_row(*, report_kind: str = "cashout") -> SimpleNamespace:
    return SimpleNamespace(
        id=7,
        run_date=RUN_DATE,
        run_type="daily",
        report_kind=report_kind,
        status=RUN_STATUS_RUNNING,
        trigger="manual",
        error=None,
        completed_at=None,
        flags_summary=None,
        flags=None,
        totals=None,
        report_path=None,
        summary_report_path=None,
        status_report_path=None,
    )


def test_reconcile_files_stops_at_first_checkpoint(staged) -> None:
    check = CancelAfter(after=1)
    with pytest.raises(RunCancelledError):
        reconcile_files(staged, Settings(), check_cancel=check)
    assert check.calls == 1


def test_reconcile_files_without_cancel_calls_every_checkpoint(staged) -> None:
    check = CancelAfter(after=10_000)
    result = reconcile_files(staged, Settings(), check_cancel=check)
    # One after the Interpay parse plus one per counterparty source.
    assert check.calls == 1 + len(result.outcomes)


def test_build_report_stops_before_writing_sheets(staged, tmp_path: Path) -> None:
    result = reconcile_files(staged, Settings())
    report = tmp_path / "report.xlsx"
    with pytest.raises(RunCancelledError):
        build_report(
            report,
            run_date=RUN_DATE,
            interpay_rows=result.interpay_rows,
            outcomes=result.outcomes,
            lines=result.lines,
            flags=result.flags,
            check_cancel=CancelAfter(after=1),
        )
    assert not report.exists()


def test_build_report_checks_rows_in_batches(monkeypatch) -> None:
    calls: list[int] = []

    def check() -> None:
        calls.append(1)

    monkeypatch.setattr(report_builder, "CANCEL_CHECK_ROWS", 3)
    for idx in range(1, 10):
        report_builder._row_check(check, idx)
    assert len(calls) == 3  # rows 3, 6, 9


def test_perform_run_marks_cancelled_and_removes_workbook(staged, tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    settings = Settings()
    db = FakeSession()
    run = _run_row()

    # Let the reconciliation finish, then cancel while the workbook is written.
    check = CancelAfter(after=4)
    perform_run(db, run, files=staged, settings=settings, check_cancel=check)  # type: ignore[arg-type]

    assert run.status == RUN_STATUS_CANCELLED
    assert run.error == "Cancelled on request"
    assert run.completed_at is not None
    assert run.report_path is None
    assert list(output.iterdir()) == []
    # One commit releases the connection before the engine works, one writes the outcome.
    assert db.commits == 2


def test_perform_run_keeps_cancel_reason_written_by_api(staged, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(tmp_path))
    run = _run_row()
    run.error = "Cancelled by ra.manager@example.com"  # set by POST /runs/{id}/cancel

    perform_run(
        FakeSession(),  # type: ignore[arg-type]
        run,
        files=staged,
        settings=Settings(),
        check_cancel=CancelAfter(after=1),
    )
    assert run.status == RUN_STATUS_CANCELLED
    assert run.error == "Cancelled by ra.manager@example.com"


def test_perform_run_without_cancel_completes(staged, tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    run = _run_row()

    perform_run(FakeSession(), run, files=staged, settings=Settings())  # type: ignore[arg-type]

    assert run.status == "completed"
    assert run.error is None
    assert Path(run.report_path).exists()
    assert run.summary_report_path is None
    assert run.status_report_path is None
    assert run.totals["reconciliation"]
    assert run.flags_summary


def test_perform_run_status_update_only(staged, tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    run = _run_row(report_kind="status_update")

    perform_run(FakeSession(), run, files=staged, settings=Settings())  # type: ignore[arg-type]

    assert run.status == "completed"
    assert run.report_path is None
    assert run.summary_report_path is None
    assert Path(run.status_report_path).exists()
    assert run.flags_summary
    assert list(output.iterdir()) == [Path(run.status_report_path)]


def test_perform_run_summary_only(staged, tmp_path: Path, monkeypatch):
    output = tmp_path / "output"
    output.mkdir()
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(output))
    run = _run_row(report_kind="summary")

    perform_run(FakeSession(), run, files=staged, settings=Settings())  # type: ignore[arg-type]

    assert run.status == "completed"
    assert run.report_path is None
    assert run.status_report_path is None
    assert Path(run.summary_report_path).exists()
    assert run.flags_summary
    assert list(output.iterdir()) == [Path(run.summary_report_path)]


def test_perform_run_other_errors_still_fail(staged, tmp_path: Path, monkeypatch):
    monkeypatch.setenv("RECON_OUTPUT_DIR", str(tmp_path))
    run = _run_row()

    def boom() -> None:
        raise RuntimeError("disk on fire")

    with pytest.raises(RuntimeError):
        perform_run(FakeSession(), run, files=staged, settings=Settings(), check_cancel=boom)  # type: ignore[arg-type]
    assert run.status == RUN_STATUS_FAILED
    assert run.error == "disk on fire"
