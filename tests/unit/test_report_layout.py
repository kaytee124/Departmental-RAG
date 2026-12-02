"""Generated workbook follows the analyst template column order."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from app.core.config import Settings
from app.revenue_assurance.report_builder import RECON_SIGNOFF, build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    INTERPAY_SHEET_NAME,
    SHEET_NAMES,
    SourceKey,
)
from openpyxl import load_workbook

from tests.fixtures.reconciliation.builders import EXPECTED_RECON_CELLS, write_fixture_set


def test_interpay_drops_sr_and_voda_reference_is_column_e(tmp_path: Path) -> None:
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    staged = {SourceKey(key): path for key, path in write_fixture_set(incoming).items()}
    result = reconcile_files(staged, Settings())
    report = tmp_path / "report.xlsx"
    build_report(
        report,
        run_date=date(2026, 8, 10),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    workbook = load_workbook(report)
    try:
        interpay_headers = [cell.value for cell in workbook[INTERPAY_SHEET_NAME][1]]
        assert interpay_headers[0] == "Transaction ID"
        assert "Sr#" not in interpay_headers
        assert interpay_headers[2] == "System Trans ID"
        assert interpay_headers[17] == "Net To Customer"  # column R
        voda = workbook[SHEET_NAMES[SourceKey.EP_VODA]]
        assert voda["E1"].value == "Reference"
        assert voda["I1"].value == "Withdrawn"
        assert voda["M1"].value == "check 2"
        assert ",NA(),0)" in str(voda["M2"].value)
        ar = workbook[SHEET_NAMES[SourceKey.AR_AIRTELTIGO]]
        assert ar["P1"].value == "status in IP"
        assert "FLAG" not in [cell.value for cell in ar[1]]
        ar_types = {ar[f"D{idx}"].value for idx in range(2, ar.max_row + 1)}
        assert ar_types == {"CASHIN", "ROLLBACK"}
        recon = workbook["Reconciliation "]
        assert recon["G4"].value is None
        assert str(recon["C5"].value).startswith("=SUMIFS(Interpay!R:R")
        assert recon["C20"].value == 0
        assert "#n/a" in str(recon["C28"].value).lower()
        assert ",0," in str(recon["C28"].value)
        assert "B2:E2" in [str(r) for r in recon.merged_cells.ranges]
        assert recon["B2"].font.name == "Book Antiqua"
        assert recon["B2"].font.size == 48
        assert recon["B2"].font.bold is True
        assert recon["B2"].alignment.horizontal == "center"
        assert recon["C5"].number_format == '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'
        assert recon["C5"].border.left.style == "thin"
        assert recon["C5"].border.top.style == "thin"
        assert recon["B4"].border.left.style == "medium"
        assert recon["C39"].border.left.style == "medium"
        assert recon["C40"].border.bottom.style == "double"
        assert recon.sheet_view.zoomScale == 10
        assert recon.sheet_view.showGridLines is False
        assert recon.sheet_properties.tabColor.rgb == "FFFFFF00"
        for coordinate, label in RECON_SIGNOFF.items():
            assert recon[coordinate].value == label
            assert recon[coordinate].font.name == "Times New Roman"
        assert workbook.active.title == "Reconciliation "
        assert workbook["Interpay"].auto_filter.ref is not None
        assert workbook.sheetnames[-1] == FLAGS_SHEET_NAME
        flags_sheet = workbook[FLAGS_SHEET_NAME]
        assert flags_sheet["A1"].value == "Receipt No."
        assert flags_sheet.auto_filter.ref is None
        assert flags_sheet["A1"].font.name == "Aptos Narrow"
        assert flags_sheet["A1"].font.size == 11
        assert flags_sheet["A1"].font.bold is True
        assert flags_sheet["A1"].border.left.style == "medium"
        assert flags_sheet["B1"].border.left.style == "thin"
        assert flags_sheet["I2"].number_format == (
            '_(* #,##0.00_);_(* \\(#,##0.00\\);_(* "-"??_);_(@_)'
        )
        assert flags_sheet["I4"].value == "=SUM(I2:I3)"
        header_values = [cell.value for cell in flags_sheet[1]]
        assert any(value is not None and "REMARKS" in str(value).upper() for value in header_values)
        sheet_values = {
            str(cell.value)
            for row in flags_sheet.iter_rows()
            for cell in row
            if cell.value is not None
        }
        assert "7777" in sheet_values
        assert "RB1" in sheet_values
        assert "9003" in sheet_values
        assert "9008" in sheet_values
        assert "MP1" not in sheet_values
        assert flags_sheet.column_dimensions["A"].width == 17.0
    finally:
        workbook.close()

    expected = {cell: float(value) for cell, value in result.lines.cells().items()}
    cached = load_workbook(report, data_only=True)
    try:
        recon_cached = cached["Reconciliation "]
        for cell in ("C5", "E8", "C39", "E39"):
            assert recon_cached[cell].value == pytest.approx(expected[cell], abs=0.01), cell
        ghipss = cached[SHEET_NAMES[SourceKey.GHIPSS]]
        assert ghipss["I4"].value == "#N/A"
        voda_cached = cached[SHEET_NAMES[SourceKey.EP_VODA]]
        assert voda_cached["M4"].value == "#N/A"
        assert voda_cached["N4"].value == "#N/A"
        assert voda_cached["O4"].value == "#N/A"
    finally:
        cached.close()


def test_november_export_shapes_land_on_template_columns(tmp_path: Path) -> None:
    """06.11.2026 exports: Interpush CSV with two unnamed columns, GHIPSS with renamed
    columns. The sheet layout (and so the Reconciliation SUMIFS) must not move."""
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    staged = {
        SourceKey(key): path for key, path in write_fixture_set(incoming, layout="2026-11").items()
    }
    result = reconcile_files(staged, Settings())
    # Same transactions as the August set -> same line items.
    assert result.lines.cells() == {
        cell: pytest.approx(value) for cell, value in EXPECTED_RECON_CELLS.items()
    }

    report = tmp_path / "report_nov.xlsx"
    build_report(
        report,
        run_date=date(2026, 11, 6),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    workbook = load_workbook(report)
    try:
        push = workbook[SHEET_NAMES[SourceKey.INTERPUSH]]
        assert [push[f"{c}1"].value for c in "ABCDEF"] == [
            "Id",
            "External id",
            None,
            "Date",
            "Status",
            "Type",
        ]
        assert push["AX1"].value == "Amount"
        assert push["AY1"].value == "Currency"
        assert push["AZ1"].value == "INTERPAY"
        assert push["C2"].value == 9001
        assert push["E2"].value == "Successful"
        assert push["F2"].value == "Transfer"
        assert push["AX2"].value == -100
        header_cells = [push.cell(1, i).value for i in range(1, push.max_column + 1)]
        assert header_cells.count("Amount") == 1  # extra blank raw column D was dropped

        ghipss = workbook[SHEET_NAMES[SourceKey.GHIPSS]]
        assert [ghipss[f"{c}1"].value for c in "ABCF"] == [
            "Reference",
            "Institution Code",
            "Institution Name",
            "Transaction Amount",
        ]
        assert ghipss["B2"].value == "300591"
        assert ghipss["C2"].value == "MTN"
        assert ghipss["F2"].value == 10  # "10.00" text -> number so SUMIFS can add it
    finally:
        workbook.close()

    cached = load_workbook(report, data_only=True)
    try:
        recon_cached = cached["Reconciliation "]
        for cell in ("E8", "E17", "C5", "E39"):
            assert recon_cached[cell].value == pytest.approx(
                EXPECTED_RECON_CELLS[cell], abs=0.01
            ), cell
    finally:
        cached.close()
