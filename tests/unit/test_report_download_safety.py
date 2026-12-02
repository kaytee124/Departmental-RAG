"""Path-under-root checks for reconciliation workbook downloads."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.revenue_assurance.report_download import (
    UnsafeReportPathError,
    resolve_report_file,
)


def test_resolve_report_file_accepts_path_under_output(tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    report = root / "CASHOUT_RECON_run1.xlsx"
    report.write_bytes(b"PK\x03\x04")
    assert resolve_report_file(str(report), output_root=root) == report.resolve()


def test_resolve_report_file_rejects_empty_and_missing(tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    with pytest.raises(FileNotFoundError):
        resolve_report_file(None, output_root=root)
    with pytest.raises(FileNotFoundError):
        resolve_report_file(str(root / "missing.xlsx"), output_root=root)


def test_resolve_report_file_rejects_path_outside_output(tmp_path: Path) -> None:
    root = tmp_path / "output"
    root.mkdir()
    outside = tmp_path / "secrets.xlsx"
    outside.write_bytes(b"PK\x03\x04")
    with pytest.raises(UnsafeReportPathError):
        resolve_report_file(str(outside), output_root=root)

    # Traversal-style path that would escape if not resolved under root.
    decoy = root / "nested"
    decoy.mkdir()
    traversal = decoy / ".." / ".." / "secrets.xlsx"
    # Create the escaped target the traversal would hit if allowed.
    assert outside.exists()
    with pytest.raises(UnsafeReportPathError):
        resolve_report_file(str(traversal), output_root=root)
