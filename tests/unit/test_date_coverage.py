"""Business-date coverage warnings (wrong-day export staged under a run date)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.core.config import Settings
from app.revenue_assurance.date_coverage import (
    coverage_warning,
    coverage_warnings,
    date_range,
)
from app.revenue_assurance.parsers import ghipss
from app.revenue_assurance.runner import _totals_json, reconcile_files
from app.revenue_assurance.schemas import SourceKey

from tests.fixtures.reconciliation.builders import write_fixture_set, write_xlsx

FIXTURE_DAY = date(2026, 8, 10)

_GHIPSS_HEADERS = [
    "Reference",
    "FI Code",
    "FI Name",
    "Txn Type",
    "Src Account Number",
    "Dest Account Number",
    "Action Code",
    "Action Code Desc",
    "Amount",
    "Transaction Date",
]


def _ghipss_file(path: Path, *dates: str) -> Path:
    rows = [
        [
            f"0000017{index:05d}",
            "300591",
            "MTN GHANA",
            "GIP",
            "0240222539911",
            "0551788726",
            "000",
            "Approved",
            "354.36",
            f"{day} 17:34:02.0",
        ]
        for index, day in enumerate(dates, start=1)
    ]
    return write_xlsx(path, _GHIPSS_HEADERS, rows)


def _staged(tmp_path: Path) -> dict[SourceKey, Path]:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    return {SourceKey(k): p for k, p in write_fixture_set(incoming).items()}


def test_date_range_reads_ghipss_transaction_dates(tmp_path: Path) -> None:
    rows = ghipss.parse(_ghipss_file(tmp_path / "gh.xlsx", "2026-11-13", "2026-11-12"))
    assert date_range(SourceKey.GHIPSS, rows) == (date(2026, 11, 12), date(2026, 11, 13))


def test_next_day_ghipss_export_warns(tmp_path: Path) -> None:
    rows = ghipss.parse(_ghipss_file(tmp_path / "gh.xlsx", "2026-11-13", "2026-11-13"))
    text = coverage_warning(SourceKey.GHIPSS, rows, date(2026, 11, 12))
    assert text is not None
    assert text.startswith("GHIPSS file covers 13.11.2026 only, but this run is for 12.11.2026.")
    assert "stage the 12.11.2026 export" in text


def test_multi_day_export_spanning_run_date_is_fine(tmp_path: Path) -> None:
    rows = ghipss.parse(_ghipss_file(tmp_path / "gh.xlsx", "2026-10-30", "2026-11-01"))
    assert coverage_warning(SourceKey.GHIPSS, rows, date(2026, 10, 31)) is None


def test_empty_or_undated_rows_do_not_warn() -> None:
    assert coverage_warning(SourceKey.GHIPSS, [], date(2026, 11, 12)) is None
    assert coverage_warnings(date(2026, 11, 12), [], {}) == []


def test_reconcile_files_matching_day_has_no_warnings(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings(), run_date=FIXTURE_DAY)
    assert result.warnings == []
    assert "warnings" not in _totals_json(result)


def test_reconcile_files_wrong_day_warns_per_source(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings(), run_date=date(2026, 8, 12))
    labels = {text.split(" file covers ")[0] for text in result.warnings}
    assert {"Interpay", "GHIPSS", "TCS"} <= labels
    totals = _totals_json(result)
    assert totals["warnings"] == result.warnings
    assert all("12.08.2026" in text for text in totals["warnings"])


def test_reconcile_files_without_run_date_skips_check(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings())
    assert result.warnings == []
