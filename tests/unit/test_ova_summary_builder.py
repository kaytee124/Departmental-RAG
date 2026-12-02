"""Merchant & OVA workbook: BP blank, live OVA formulas, Sheet1 flags."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from app.core.config import Settings
from app.revenue_assurance.ova_summary_builder import (
    OVA_SHEET_ORDER,
    build_merchant_ova_report,
    report_title,
)
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    REPORT_KIND_STATUS_UPDATE,
    REPORT_KIND_SUMMARY,
    SourceKey,
)
from openpyxl import load_workbook

from tests.fixtures.reconciliation.builders import write_fixture_set

RUN_DATE = date(2026, 8, 10)
AS_OF_6AM = datetime(2026, 8, 10, 6, 0, 0)
AS_OF_END = datetime(2026, 8, 10, 23, 59, 59)


def _build(tmp_path: Path, *, kind: str, as_of: datetime):
    incoming = tmp_path / "incoming"
    incoming.mkdir()
    staged = {SourceKey(key): path for key, path in write_fixture_set(incoming).items()}
    result = reconcile_files(staged, Settings(), run_date=RUN_DATE)
    path = tmp_path / f"{kind}.xlsx"
    warnings = build_merchant_ova_report(
        path,
        kind=kind,  # type: ignore[arg-type]
        run_date=RUN_DATE,
        as_of=as_of,
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        flags=result.flags,
        lines=result.lines,
    )
    return path, warnings, result


def _ova_header_row(sheet) -> int:
    for row_idx in range(1, sheet.max_row + 1):
        if sheet[f"D{row_idx}"].value == "Airteltigo":
            return row_idx
    raise AssertionError("OVA block header (Airteltigo) not found")


def test_summary_title_uses_clock_and_status_uses_date() -> None:
    assert report_title(REPORT_KIND_SUMMARY, RUN_DATE, AS_OF_6AM) == (
        "MERCHANT & OVA REPORT AS AT 6AM (10.08.2026)"
    )
    assert report_title(REPORT_KIND_STATUS_UPDATE, RUN_DATE, AS_OF_6AM) == (
        "MERCHANT & OVA REPORT AS AT 10.08.2026"
    )
    noon = datetime(2026, 8, 10, 12, 0, 0)
    assert "12PM" in report_title(REPORT_KIND_SUMMARY, RUN_DATE, noon)


def test_ova_workbook_sheets_formulas_flags_and_blank_bp(tmp_path: Path) -> None:
    path, warnings, result = _build(tmp_path, kind=REPORT_KIND_STATUS_UPDATE, as_of=AS_OF_END)
    assert warnings == []
    assert any(f.flag.value == "DUPLICATE" for f in result.flags)
    workbook = load_workbook(path)
    assert workbook.sheetnames[:-1] == list(OVA_SHEET_ORDER)
    assert workbook.sheetnames[-1] == FLAGS_SHEET_NAME
    assert workbook["Sheet8"].sheet_state == "hidden"

    summary = workbook[OVA_SHEET_ORDER[0]]
    assert summary["B3"].value == "MERCHANT & OVA REPORT AS AT 10.08.2026"
    assert summary["B3"].font.size == 11
    assert summary["B3"].font.bold is True
    assert "B3:H3" in [str(r) for r in summary.merged_cells.ranges]
    assert summary.sheet_view.showGridLines is False
    assert summary["I6"].value == "BP OVA"
    assert summary["I7"].value == 0
    assert 'SUMIFS(BP!AW:AW,BP!E:E,"DEBIT"' in str(summary["I8"].value)
    assert 'BP!I:I,"BLUPAY"' in str(summary["I9"].value)
    assert summary["I12"].value == "=SUM(BP!Y:Y)"
    assert summary["I10"].value == "=I7+I8+I9-I12"

    # Status: Merchant Name grouping, cashout block pinned at 33–42.
    labels = []
    for row_idx in range(7, 31):
        value = summary[f"B{row_idx}"].value
        if value is None:
            break
        labels.append(value)
    assert "Grand Total" in labels
    merchant_labels = [name for name in labels if name != "Grand Total"]
    assert "Alpha Merchant" in merchant_labels
    assert "Interpush" not in merchant_labels

    assert summary["D33"].value == "Airteltigo"
    assert summary["B42"].value == "VARIANCE"
    assert "B36:B38" in [str(r) for r in summary.merged_cells.ranges]
    header = _ova_header_row(summary)
    assert header == 33
    in_row = header + 2
    out_row = header + 3
    usage_row = header + 8
    assert summary[f"F{in_row}"].value == ('=SUMIF(interpush!O:O,"Interpush ova",interpush!AX:AX)')
    assert "telecel!H:H" in str(summary[f"G{in_row}"].value)
    assert "EMERGENT REMITTANCE" in str(summary[f"H{in_row}"].value)
    assert "ghipss!J:J" in str(summary[f"E{out_row}"].value)
    assert "tcs!K:K" in str(summary[f"E{out_row}"].value)
    assert "interpay!AK:AK" in str(summary[f"D{usage_row}"].value)
    assert "SUMIFS(BP" not in str(summary[f"I{in_row}"].value)

    interpay = workbook["interpay"]
    assert interpay["AI1"].value == "INTERPUSH"
    assert interpay["AJ1"].value == "TELECEL"
    assert interpay["AK1"].value == "GHIPSS"
    assert interpay["AL1"].value == "TCS"
    assert interpay["AM1"].value == "EPREMIT"
    assert "interpush!C:C" in str(interpay["AI2"].value)
    assert "telecel!E:E" in str(interpay["AJ2"].value)
    assert "ghipss!A:A" in str(interpay["AK2"].value)

    interpush = workbook["interpush"]
    assert interpush.cell(1, 52).value == "IP"  # AZ

    epremit = workbook["epremit"]
    assert epremit.cell(1, 52).value is None  # AZ blank

    telecel = workbook["telecel"]
    assert telecel["E1"].value == "Reference"
    assert telecel["M1"].value == "IP"
    assert "interpay!C:C" in str(telecel["M2"].value)

    ghipss = workbook["ghipss"]
    assert ghipss["J1"].value == "AMOUNT"
    assert ghipss["L1"].value == "interpay"
    assert str(ghipss["B2"].value).startswith("=TEXT(A2")

    tcs = workbook["tcs"]
    assert tcs["K1"].value is None
    assert tcs["L1"].value == "REMARKS"

    bp = workbook["BP"]
    assert bp.max_row == 1
    assert bp["A1"].value == "Id"

    settlement = workbook["settlement"]
    assert settlement.max_row == 1
    assert settlement["A1"].value == "TRANSACTION_DATE"

    flags_sheet = workbook[FLAGS_SHEET_NAME]
    assert flags_sheet.max_row > 1
    header_vals = [cell.value for cell in flags_sheet[1] if cell.value]
    assert any(str(v).startswith("REMARKS") for v in header_vals)


def test_summary_window_drops_rows_after_as_of(tmp_path: Path) -> None:
    """Fixture Interpay is 11:59PM — excluded from a 6AM as-of summary."""
    path, _warnings, result = _build(tmp_path, kind=REPORT_KIND_SUMMARY, as_of=AS_OF_6AM)
    assert result.interpay_rows  # unfiltered recon still has rows
    workbook = load_workbook(path)
    interpay = workbook["interpay"]
    # Header only: every fixture timestamp is after 06:00.
    assert interpay.max_row == 1
    summary = workbook["summary"]
    assert summary["B3"].value == "MERCHANT & OVA REPORT AS AT 6AM (10.08.2026)"
    assert summary["B7"].value == "Grand Total"
    assert summary["C7"].value == 0
    # Empty merchant block still keeps OVA cashout fixed at rows 32–41.
    assert summary["D32"].value == "Airteltigo"
    assert summary["B41"].value == "VARIANCE"
    # Sheet1 still has full-match flags even when source tabs are empty.
    assert workbook.sheetnames[-1] == FLAGS_SHEET_NAME
    assert workbook[FLAGS_SHEET_NAME].max_row > 1


def test_sheet1_flag_taxonomy_matches_across_ova_kinds(tmp_path: Path) -> None:
    """Same staged inputs → same engine flags / Sheet1 presence on Summary and Status."""
    summary_dir = tmp_path / "s"
    status_dir = tmp_path / "t"
    summary_dir.mkdir()
    status_dir.mkdir()
    summary_path, _, summary_result = _build(summary_dir, kind=REPORT_KIND_SUMMARY, as_of=AS_OF_END)
    status_path, _, status_result = _build(
        status_dir, kind=REPORT_KIND_STATUS_UPDATE, as_of=AS_OF_END
    )
    assert {f.flag.value for f in summary_result.flags} == {
        f.flag.value for f in status_result.flags
    }
    summary_wb = load_workbook(summary_path)
    status_wb = load_workbook(status_path)
    try:
        assert summary_wb.sheetnames[-1] == FLAGS_SHEET_NAME
        assert status_wb.sheetnames[-1] == FLAGS_SHEET_NAME
        assert summary_wb[FLAGS_SHEET_NAME].max_row == status_wb[FLAGS_SHEET_NAME].max_row
        assert summary_wb[FLAGS_SHEET_NAME].max_row > 1
    finally:
        summary_wb.close()
        status_wb.close()


def test_summary_layout_merchant_name_and_fixed_ova(tmp_path: Path) -> None:
    """CURRENT Summary: Merchant Name table, OVA block pinned at 32–41, Aptos 11 title."""
    path, _warnings, _result = _build(tmp_path, kind=REPORT_KIND_SUMMARY, as_of=AS_OF_END)
    workbook = load_workbook(path)
    summary = workbook["summary"]

    assert summary["B3"].font.size == 11
    assert summary["B3"].font.bold is True
    assert "B3:H3" in [str(r) for r in summary.merged_cells.ranges]
    assert summary.sheet_view.showGridLines is False

    # Grouped by Merchant Name (not OVA Name like Interpush / Airtel).
    labels = []
    for row_idx in range(7, 31):
        value = summary[f"B{row_idx}"].value
        if value is None:
            break
        labels.append(value)
    assert "Grand Total" in labels
    merchant_labels = [name for name in labels if name != "Grand Total"]
    assert merchant_labels
    assert "Alpha Merchant" in merchant_labels
    assert "Interpush" not in merchant_labels
    assert "Airtel" not in merchant_labels
    assert labels.index("Grand Total") <= 23  # row 30 max → offset from 7

    assert summary["D32"].value == "Airteltigo"
    assert summary["F34"].value == ('=SUMIF(interpush!O:O,"Interpush ova",interpush!AX:AX)')
    assert "telecel!H:H" in str(summary["G34"].value)
    assert summary["B35"].value == "TRANSFER OUT"
    assert "B35:B37" in [str(r) for r in summary.merged_cells.ranges]
    assert summary["B41"].value == "VARIANCE"
    assert summary["I7"].value == 0
    assert 'SUMIFS(BP!AW:AW,BP!E:E,"DEBIT"' in str(summary["I8"].value)
    assert 'BP!I:I,"BLUPAY"' in str(summary["I9"].value)
    assert summary["I12"].value == "=SUM(BP!Y:Y)"
