"""Generate Status update from NEw templte Nov-17 exports and assert layout.

Skips when the local ``NEw templte`` folder (or its Interpay file) is absent —
those binaries are local references, not committed fixtures.

EP Remit in the folder may lack the misspelled ``ternal id`` join column; the
builder still writes the epremit sheet (possibly empty of matches). BP is not
parsed. GHIPSS August-shaped headers map onto OVA columns where aliases exist;
Action Code Desc (I) may stay empty for that export shape.
"""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

import pytest
from app.core.config import Settings
from app.revenue_assurance.ova_summary_builder import (
    OVA_SHEET_ORDER,
    build_merchant_ova_report,
)
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    REPORT_KIND_STATUS_UPDATE,
    SourceKey,
)
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[2] / "NEw templte"
RUN_DATE = date(2026, 11, 17)

_FILES = {
    SourceKey.INTERPAY: "Interpay 11_17_2026_to_11_17_2026_20261118_055952.xlsx",
    SourceKey.INTERPUSH: "Interpush 2026-11-17_2026-11-18.csv",
    SourceKey.EP_REMIT: "EP Remit 2026-11-17_2026-11-18.csv",
    SourceKey.GHIPSS: "GHIPPSS20261118_060601.xlsx",
    SourceKey.TCS: "300473_tcs_2026-11-17.xlsx",
    SourceKey.AR_AIRTELTIGO: "AIRTELTIGO.xlsx",
    SourceKey.EP_VODA: "Voda_20261118075456.xls",
}


def _staged() -> dict[SourceKey, Path] | None:
    if not (ROOT / _FILES[SourceKey.INTERPAY]).is_file():
        return None
    staged: dict[SourceKey, Path] = {}
    for source, name in _FILES.items():
        path = ROOT / name
        if path.is_file():
            staged[source] = path
    return staged if SourceKey.INTERPAY in staged else None


def test_status_update_from_new_templte(tmp_path: Path) -> None:
    staged = _staged()
    if staged is None:
        pytest.skip("NEw templte Nov-17 source files not present")

    result = reconcile_files(staged, Settings(), run_date=RUN_DATE)
    assert result.interpay_rows
    assert result.flags

    path = tmp_path / "status_update_2026_11_17.xlsx"
    build_merchant_ova_report(
        path,
        kind=REPORT_KIND_STATUS_UPDATE,
        run_date=RUN_DATE,
        as_of=datetime(2026, 11, 17, 23, 59, 59),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        flags=result.flags,
        lines=result.lines,
    )
    assert path.is_file()
    assert path.stat().st_size > 10_000

    workbook = load_workbook(path, read_only=False)
    try:
        assert workbook.sheetnames[:-1] == list(OVA_SHEET_ORDER)
        assert workbook.sheetnames[-1] == FLAGS_SHEET_NAME
        assert workbook["Sheet8"].sheet_state == "hidden"

        summary = workbook["summary"]
        assert summary["B3"].value == "MERCHANT & OVA REPORT AS AT 17.11.2026"
        assert "B3:H3" in [str(r) for r in summary.merged_cells.ranges]
        assert summary["I6"].value == "BP OVA"
        assert summary["I7"].value == 0
        assert 'SUMIFS(BP!AW:AW,BP!E:E,"DEBIT"' in str(summary["I8"].value)
        assert 'BP!I:I,"BLUPAY"' in str(summary["I9"].value)
        assert summary["I12"].value == "=SUM(BP!Y:Y)"

        # OVA cashout block pinned at rows 33–42 (Status template).
        assert summary["D33"].value == "Airteltigo"
        assert summary["B42"].value == "VARIANCE"
        assert summary["B3"].font.size == 11
        assert summary.sheet_view.showGridLines is False
        header = 33
        in_row = header + 2
        out_row = header + 3
        usage_row = header + 8
        assert "SUMIF(interpush!O:O" in str(summary[f"F{in_row}"].value)
        assert "telecel!H:H" in str(summary[f"G{in_row}"].value)
        assert "ghipss!J:J" in str(summary[f"E{out_row}"].value)
        assert "interpay!AK:AK" in str(summary[f"D{usage_row}"].value)

        interpay = workbook["interpay"]
        assert interpay["AI1"].value == "INTERPUSH"
        assert interpay["AJ1"].value == "TELECEL"
        assert interpay["AK1"].value == "GHIPSS"
        assert interpay["AL1"].value == "TCS"
        assert interpay["AM1"].value == "EPREMIT"
        assert interpay.max_row > 100

        ghipss = workbook["ghipss"]
        assert ghipss["J1"].value == "AMOUNT"
        assert ghipss["L1"].value == "interpay"
        if ghipss.max_row >= 2:
            assert str(ghipss["B2"].value).startswith("=TEXT(A2")

        assert workbook["BP"].max_row == 1
        assert workbook["interpush"].cell(1, 52).value == "IP"
        assert workbook["epremit"].cell(1, 52).value is None
        assert workbook["tcs"]["K1"].value is None
        assert workbook["tcs"]["L1"].value == "REMARKS"

        flags_sheet = workbook[FLAGS_SHEET_NAME]
        assert flags_sheet.max_row > 1
        assert any(str(cell.value).startswith("REMARKS") for cell in flags_sheet[1] if cell.value)
    finally:
        workbook.close()

    # Same engine flag taxonomy cashout would raise for these files.
    assert result.flags
    assert any(count for count in _flag_counts(result.flags).values())


def _flag_counts(flags) -> dict[str, int]:
    counts: dict[str, int] = {}
    for record in flags:
        key = record.flag.value
        counts[key] = counts.get(key, 0) + 1
    return counts
