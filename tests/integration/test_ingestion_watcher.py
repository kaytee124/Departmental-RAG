"""Watcher staging + settle-window auto-run integration.

Exercises the staging scan and auto-run orchestration as deterministic calls
(no live watchdog observer threads — the observer and the poll loop only wire
events/ticks to the same maybe_autorun function tested here).

Auto-run rule under test: Interpay staged + no file for the date changed
within the settle window -> run fires, even for a PARTIAL dump (missing
counterparties reconcile as 0 transactions).
"""

from __future__ import annotations

import time
from datetime import date
from pathlib import Path

import pytest
from app.core.config import Settings
from app.models.reconciliation import ReconciliationRun
from app.revenue_assurance.ingestion.source_detector import scan_incoming
from app.revenue_assurance.ingestion.watcher import autorun_ready, maybe_autorun
from app.revenue_assurance.report_builder import STATIC_RECON_CELLS
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    INTERPAY_SHEET_NAME,
    RECONCILIATION_SHEET_NAME,
    SHEET_NAMES,
    SourceKey,
)
from openpyxl import load_workbook
from sqlalchemy import text

from tests.fixtures.reconciliation.builders import (
    EXPECTED_FLAGS_SUMMARY,
    EXPECTED_RECON_CELLS,
    write_fixture_set,
)

BUSINESS_DATE = date(2026, 8, 10)

EXPECTED_SHEETS = {
    INTERPAY_SHEET_NAME,
    *SHEET_NAMES.values(),
    RECONCILIATION_SHEET_NAME,
    FLAGS_SHEET_NAME,
}


@pytest.fixture
def recon_tables_clean(db):
    def _wipe():
        db.execute(text("DELETE FROM reconciliation_files"))
        db.execute(text("DELETE FROM reconciliation_runs"))
        db.commit()

    _wipe()
    yield
    _wipe()


def make_settings(tmp_path: Path, *, settle_seconds: int = 0) -> Settings:
    return Settings(
        recon_incoming_dir=str(tmp_path / "incoming"),
        recon_output_dir=str(tmp_path / "output"),
        recon_autorun_settle_seconds=settle_seconds,
    )


def test_autorun_gating_needs_interpay_and_settled_files(tmp_path, recon_tables_clean):
    settings = make_settings(tmp_path)
    incoming = Path(settings.recon_incoming_dir)
    incoming.mkdir(parents=True)
    now = time.time()

    # No Interpay staged -> never ready, regardless of the settle window.
    write_fixture_set(incoming, omit=frozenset({"interpay"}))
    staged = scan_incoming(incoming, settings.recon_filename_pattern_map())
    assert not autorun_ready(staged[BUSINESS_DATE], settings, now)
    assert maybe_autorun(settings) == []

    # Interpay staged but files still "hot" (within the settle window) -> wait.
    write_fixture_set(incoming)
    staged = scan_incoming(incoming, settings.recon_filename_pattern_map())
    now = time.time()  # fresh snapshot: the rewrite above bumped every mtime
    hot = make_settings(tmp_path, settle_seconds=3600)
    assert not autorun_ready(staged[BUSINESS_DATE], hot, now)

    # Settled (settle window 0) -> ready, even though the set could grow later.
    assert autorun_ready(staged[BUSINESS_DATE], settings, now)


def test_autorun_runs_full_pipeline_once(tmp_path, db, recon_tables_clean):
    settings = make_settings(tmp_path)
    incoming = Path(settings.recon_incoming_dir)
    incoming.mkdir(parents=True)
    write_fixture_set(incoming)

    run_ids = maybe_autorun(settings)
    assert len(run_ids) == 1

    run = db.get(ReconciliationRun, run_ids[0])
    assert run is not None
    assert run.status == "completed"
    assert run.trigger == "auto"
    assert run.run_date == BUSINESS_DATE
    assert run.flags_summary == EXPECTED_FLAGS_SUMMARY

    # Totals are keyed by the template's own Reconciliation cell coordinates.
    assert run.totals["reconciliation"] == EXPECTED_RECON_CELLS

    # Zero-file source reconciles as 0 transactions without blocking.
    assert run.totals["row_counts"]["ep_remit"]["total"] == 0
    # Internal transfers were parsed and excluded, not lost.
    assert run.totals["row_counts"]["interpush"]["internal"] == 1
    assert run.totals["row_counts"]["ep_voda"]["internal"] == 1

    report = Path(run.report_path)
    assert report.is_file()
    assert run.summary_report_path is None
    assert run.status_report_path is None
    assert (run.report_kind or "cashout") == "cashout"
    workbook = load_workbook(report)
    try:
        assert set(workbook.sheetnames) == EXPECTED_SHEETS
        recon_sheet = workbook[RECONCILIATION_SHEET_NAME]
        # Wired cells are live formulas (Excel recomputes on open); C20 and
        # E38 are static engine values. Column G is not written. Numbers
        # themselves are asserted via run.totals above.
        for cell, expected in EXPECTED_RECON_CELLS.items():
            if cell.startswith("G"):
                continue
            value = recon_sheet[cell].value
            if cell in STATIC_RECON_CELLS:
                assert float(value) == expected, cell
            else:
                assert str(value).startswith("="), cell
        assert recon_sheet["C39"].value == "=SUM(C5:C38)"
        assert recon_sheet["E39"].value == "=SUM(E5:E38)"
        assert recon_sheet["C40"].value == "=C39-E39"
        for coordinate, label in (
            ("B43", "PREPARED BY: SAMUEL ARTHUR"),
            ("C43", "CHECKED BY: PRINCE LARSH OTOO"),
            ("E43", "APPROVED BY: STEPHEN KWADWO NTIRI"),
            ("B45", "SIGNATURE"),
        ):
            assert recon_sheet[coordinate].value == label
    finally:
        workbook.close()

    # Same staged files scanned again -> deduplicated, no second run.
    assert maybe_autorun(settings) == []
    remaining = db.execute(text("SELECT count(*) FROM reconciliation_runs")).scalar()
    assert remaining == 1


def test_autorun_fires_for_partial_dump(tmp_path, db, recon_tables_clean):
    """A folder dump missing GHIPSS + EP Voda still auto-generates the report."""
    settings = make_settings(tmp_path)
    incoming = Path(settings.recon_incoming_dir)
    incoming.mkdir(parents=True)
    write_fixture_set(incoming, omit=frozenset({"ghipss", "ep_voda"}))

    run_ids = maybe_autorun(settings)
    assert len(run_ids) == 1

    run = db.get(ReconciliationRun, run_ids[0])
    assert run.status == "completed"
    assert run.totals["row_counts"]["ghipss"]["total"] == 0
    assert run.totals["row_counts"]["ep_voda"]["total"] == 0
    # GHIPSS/Voda lines zero out; staged sources keep their numbers.
    assert run.totals["reconciliation"]["E17"] == 0.0
    assert run.totals["reconciliation"]["E27"] == 0.0
    assert run.totals["reconciliation"]["C5"] == EXPECTED_RECON_CELLS["C5"]
    assert run.totals["reconciliation"]["E8"] == EXPECTED_RECON_CELLS["E8"]

    workbook = load_workbook(Path(run.report_path))
    try:
        assert set(workbook.sheetnames) == EXPECTED_SHEETS
        ghipss_sheet = workbook[SHEET_NAMES[SourceKey.GHIPSS]]
        assert ghipss_sheet["A2"].value == "No transactions for this source on the run date"
    finally:
        workbook.close()
