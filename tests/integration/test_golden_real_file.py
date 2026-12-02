"""Golden-number regression against the real CASHOUT RECON 10.08.2026.xlsx.

The fixture splitter derives per-source RAW export files (derived check
columns stripped), so the engine must recompute everything. Assertions pin
the template cells whose cached values were verified trustworthy in-session;
the template's broken cells (the ACCESS E38 formula) are asserted against our
corrected math instead.

Notably, the System-Trans-ID Interpush join (the template's dead "interpush"
check column joined Interpay Ref Number instead and matched zero rows)
reproduces the template's C9 = 9,600,688.10 exactly — it is ONE genuine bulk
transfer missing from Interpay (key 209477452), not a lookup artifact — so
both column totals land on 19,472,444.60 and the difference stays 0.

The generated report is LIVE: check columns and Reconciliation line items are
Excel formulas. The fidelity test below asserts the generated Reconciliation
formulas equal the real workbook's own formula texts byte-for-byte (documented
corrections excepted), and the engine's numbers remain pinned separately via
``golden_result.lines.cells()``.

Skips when the real workbook is not present (it is not committed to git).
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from app.core.config import Settings
from app.revenue_assurance.report_builder import STATIC_RECON_CELLS, build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    INTERPAY_SHEET_NAME,
    RECONCILIATION_SHEET_NAME,
    SHEET_NAMES,
    SourceKey,
)
from openpyxl import load_workbook

from tests.fixtures.reconciliation.real_file import REAL_WORKBOOK, split_real_workbook

pytestmark = pytest.mark.skipif(
    not REAL_WORKBOOK.exists(),
    reason="real CASHOUT RECON workbook not present in tests/fixtures/reconciliation",
)

RUN_DATE = date(2026, 8, 10)

# Verified against the workbook's own cached Reconciliation values, except the
# G column (the template labels those rows but never wired amounts into them)
# and C9 (recomputed with the corrected join; happens to equal the cached value).
# G18 is 0: the three Interpay "Airtel" OVA rows (1,030) are the AR cash-ins
# that E34 totals, so they route to AR by Ref Number and are not "missing in
# GHIPSS" (an earlier OVA map sent "Airtel" to GHIPSS and double-reported them).
GOLDEN_CELLS: dict[str, float] = {
    "C5": 9_871_756.50,
    "E8": 9_773_063.11,
    "C9": 9_600_688.10,
    "G10": 90.0,
    "E13": 0.0,
    "C14": 0.0,
    "E17": 9_664_291.90,
    "G18": 0.0,
    "C20": 0.0,
    "E23": 0.0,
    "E24": 0.0,
    "E27": 34_059.59,
    "C28": 0.0,
    "G30": 12.0,
    "G31": 0.0,
    "E34": 1_030.0,
    "E38": 0.0,
    "C39": 19_472_444.60,
    "E39": 19_472_444.60,
    "C40": 0.0,
    "E40": 0.0,
}

EXPECTED_SHEETS = {
    INTERPAY_SHEET_NAME,
    *SHEET_NAMES.values(),
    RECONCILIATION_SHEET_NAME,
    FLAGS_SHEET_NAME,
}


@pytest.fixture(scope="module")
def split_files(tmp_path_factory) -> dict[SourceKey, Path]:
    out_dir = tmp_path_factory.mktemp("real_split")
    return {SourceKey(key): path for key, path in split_real_workbook(out_dir).items()}


@pytest.fixture(scope="module")
def golden_result(split_files):
    return reconcile_files(split_files, Settings())


def test_golden_line_items_match_template(golden_result):
    cells = {cell: float(value) for cell, value in golden_result.lines.cells().items()}
    for cell, expected in GOLDEN_CELLS.items():
        assert cells[cell] == pytest.approx(expected, abs=0.01), cell


def test_golden_row_counts_and_flags(golden_result):
    counts = golden_result.row_counts
    assert counts["interpay"] == {"total": 9450, "internal": 0}
    assert counts["interpush"] == {"total": 303, "internal": 4}
    assert counts["ep_remit"] == {"total": 0, "internal": 0}
    assert counts["ghipss"] == {"total": 9029, "internal": 0}
    assert counts["tcs"] == {"total": 23, "internal": 0}
    assert counts["ar_airteltigo"] == {"total": 3, "internal": 0}
    assert counts["ep_voda"] == {"total": 71, "internal": 0}

    by_type: dict[str, int] = {}
    for record in golden_result.flags:
        by_type[record.flag.value] = by_type.get(record.flag.value, 0) + 1
    # This day's genuine discrepancies: the 9.6M bulk transfer + one TCS row
    # missing from Interpay; 12 successful Interpay rows absent from their
    # counterparty files (10 interpush worth 90, 1 voda worth 12 — the
    # G-column amounts — and 1 "Airtel" row with no AR cash-in by Ref Number).
    # Balanced totals -> no control flag.
    assert by_type == {"MISSING_IN_INTERPAY": 2, "MISSING_IN_COUNTERPARTY": 12}

    missing_keys = {f.key for f in golden_result.flags if f.flag.value == "MISSING_IN_INTERPAY"}
    assert missing_keys == {"209477452", "420373948"}


# Reconciliation cells that are live formulas in the generated report; their
# engine numbers stay pinned by test_golden_line_items_match_template.
# Column G is engine-only (the template never wired those reverse checks).
LIVE_RECON_CELLS = tuple(
    cell for cell in GOLDEN_CELLS if cell not in STATIC_RECON_CELLS and not cell.startswith("G")
)

# The corrected E24 appends a second term counting TCS failed code 100 (the
# template counted only 999). C28 also sums check-column 0 as well as #n/a.
# C5 also accepts the "CONFLICTATGW" spelling later Interpay exports emit.
C5_EXTRA_TERM = '+SUMIFS(Interpay!R:R,Interpay!W:W,"un-paid",Interpay!X:X,"conflictatgw")'
E24_EXTRA_TERM = '+SUMIFS(TCS!F:F,TCS!K:K,"success",TCS!H:H,"100")'
C28_EXTRA_TERM = (
    "-1*SUMIFS('EP Voda- cashout '!I:I,'EP Voda- cashout '!F:F,"
    "\"completed\",'EP Voda- cashout '!M:M,0,"
    "'EP Voda- cashout '!I:I,\"<0\")"
)


@pytest.fixture(scope="module")
def report_workbook(golden_result, tmp_path_factory):
    report_path = tmp_path_factory.mktemp("golden_report") / "golden_report.xlsx"
    build_report(
        report_path,
        run_date=RUN_DATE,
        interpay_rows=golden_result.interpay_rows,
        outcomes=golden_result.outcomes,
        lines=golden_result.lines,
        flags=golden_result.flags,
    )
    workbook = load_workbook(report_path)
    yield workbook
    workbook.close()


def _template_recon_formulas() -> dict[str, str]:
    """Read the real workbook's Reconciliation formulas, keyed by coordinate."""
    workbook = load_workbook(REAL_WORKBOOK, read_only=True, data_only=False)
    try:
        formulas: dict[str, str] = {}
        for row in workbook[RECONCILIATION_SHEET_NAME].iter_rows(min_row=1, max_row=48, max_col=8):
            for cell in row:
                if cell.value is None:
                    continue
                value = cell.value
                formulas[cell.coordinate] = (
                    str(value.text) if hasattr(value, "text") else str(value)
                )
        return formulas
    finally:
        workbook.close()


def test_generated_formulas_match_template(report_workbook):
    """The generated Reconciliation formulas are the template's own, verbatim.

    Documented corrections: C5 gains the CONFLICTATGW term; E24 gains the
    code-100 term; C28 also matches check-column 0; C20 and E38 are static 0
    (GHIPSS BAT / ACCESS out of recon totals). Column G is not written
    (template never wired those reverse-check amounts).
    """
    template = _template_recon_formulas()
    recon = report_workbook[RECONCILIATION_SHEET_NAME]
    for cell in LIVE_RECON_CELLS:
        generated = recon[cell].value
        if cell == "C5":
            assert generated == template[cell] + C5_EXTRA_TERM
        elif cell == "E24":
            assert generated == template[cell] + E24_EXTRA_TERM
        elif cell == "C28":
            assert generated == template[cell] + C28_EXTRA_TERM
        else:
            assert generated == template[cell], cell


def test_golden_report_layout(report_workbook):
    workbook = report_workbook
    assert set(workbook.sheetnames) == EXPECTED_SHEETS
    # openpyxl stores no cached formula values — Excel must compute on open.
    assert workbook.calculation.fullCalcOnLoad is True

    recon = workbook[RECONCILIATION_SHEET_NAME]
    assert recon["B2"].value == (
        "SUMMARY FOR RECONCILIATION (GHIPSS, MTN, AIRTELTIGO AND TELECEL) 10.08.2026"
    )
    assert recon["B5"].value == "Total transaction on Interpay "
    assert recon["B39"].value == "TOTAL"
    # C20 (GHIPSS BAT) and E38 (ACCESS) are static recon values.
    for cell in STATIC_RECON_CELLS:
        assert float(recon[cell].value) == pytest.approx(GOLDEN_CELLS[cell], abs=0.01), cell
    assert recon["G4"].value is None
    for cell in LIVE_RECON_CELLS:
        assert str(recon[cell].value).startswith("="), cell
    assert recon["C39"].value == "=SUM(C5:C38)"
    assert recon["C40"].value == "=C39-E39"
    assert recon["B43"].value == "PREPARED BY: SAMUEL ARTHUR"
    assert recon["C43"].value == "CHECKED BY: PRINCE LARSH OTOO"
    assert recon["E43"].value == "APPROVED BY: STEPHEN KWADWO NTIRI"
    assert recon["B45"].value == "SIGNATURE"

    # Interpay sheet: template columns (no Sr#) followed by the 7 check columns.
    interpay_sheet = workbook[INTERPAY_SHEET_NAME]
    header = [cell.value for cell in interpay_sheet[1]]
    assert header[0] == "Transaction ID"
    assert "Sr#" not in header
    assert header[-7:] == [
        "check 2-interpush",
        "interpush",
        "ep remit",
        "ep voda",
        "GHIPSS",
        "TCS",
        "AR",
    ]
    assert interpay_sheet.max_row == 9451  # header + 9,450 rows

    # Live check columns, template-exact letters (34 raw cols -> checks at
    # AI..AO like the real file). Both interpush columns carry the corrected
    # System-Trans-ID join; GHIPSS returns Institution Code, TCS the Final
    # Action Code, AR joins off Interpay Ref Number.
    assert interpay_sheet["AI2"].value == "=_xlfn.XLOOKUP(C2,Interpush!C:C,Interpush!E:E,NA(),0)"
    assert interpay_sheet["AJ2"].value == "=_xlfn.XLOOKUP(C2,Interpush!C:C,Interpush!E:E,NA(),0)"
    assert interpay_sheet["AK2"].value == (
        "=_xlfn.XLOOKUP(C2,'EP Remit'!C:C,'EP Remit'!E:E,NA(),0)"
    )
    assert interpay_sheet["AL2"].value == (
        "=_xlfn.XLOOKUP(C2,'EP Voda- cashout '!E:E,'EP Voda- cashout '!F:F,NA(),0)"
    )
    assert interpay_sheet["AM2"].value == "=_xlfn.XLOOKUP(C2,GHIPSS!A:A,GHIPSS!B:B,NA(),0)"
    assert interpay_sheet["AN2"].value == "=_xlfn.XLOOKUP(C2,TCS!A:A,TCS!H:H,NA(),0)"
    assert interpay_sheet["AO2"].value == "=_xlfn.XLOOKUP(B2,AR!M:M,AR!K:K,NA(),0)"

    # Counterparty-side live check columns at the template's own positions.
    push_sheet = workbook[SHEET_NAMES[SourceKey.INTERPUSH]]
    assert push_sheet["AZ2"].value == "=_xlfn.XLOOKUP(C2,Interpay!C:C,Interpay!X:X,NA(),0)"
    assert push_sheet["BA2"].value == "=_xlfn.XLOOKUP(C2,Interpay!C:C,Interpay!R:R,NA(),0)"
    assert push_sheet["BB2"].value == "=AX2+BA2"
    ghipss_sheet = workbook[SHEET_NAMES[SourceKey.GHIPSS]]
    assert ghipss_sheet["I2"].value == "=_xlfn.XLOOKUP(A2,Interpay!C:C,Interpay!X:X,NA(),0)"
    tcs_sheet = workbook[SHEET_NAMES[SourceKey.TCS]]
    assert tcs_sheet["K2"].value == "=_xlfn.XLOOKUP(A2,Interpay!C:C,Interpay!X:X,NA(),0)"
    ar_sheet = workbook[SHEET_NAMES[SourceKey.AR_AIRTELTIGO]]
    assert ar_sheet["P2"].value == "=_xlfn.XLOOKUP(M2,Interpay!B:B,Interpay!X:X,NA(),0)"
    voda_sheet = workbook[SHEET_NAMES[SourceKey.EP_VODA]]
    assert voda_sheet["M2"].value == "=_xlfn.XLOOKUP(E2,Interpay!C:C,Interpay!X:X,NA(),0)"
    assert voda_sheet["N2"].value == "=_xlfn.XLOOKUP(E2,Interpay!C:C,Interpay!R:R,NA(),0)"
    assert voda_sheet["O2"].value == "=I2+N2"

    assert workbook.sheetnames[-1] == FLAGS_SHEET_NAME
    flags_sheet = workbook[FLAGS_SHEET_NAME]
    assert flags_sheet["A1"].value != "DISCREPANCIES"
    assert flags_sheet["A1"].value in {"Receipt No.", "Id"}
    header_values = [cell.value for cell in flags_sheet[1]]
    assert any(value is not None and "REMARK" in str(value).upper() for value in header_values)
    assert flags_sheet["A1"].font.name == "Aptos Narrow"
    assert flags_sheet.auto_filter.ref is None


def test_partial_dump_still_generates_full_report(split_files, tmp_path):
    partial = {
        source: path
        for source, path in split_files.items()
        if source not in (SourceKey.GHIPSS, SourceKey.EP_VODA)
    }
    result = reconcile_files(partial, Settings())
    cells = {cell: float(value) for cell, value in result.lines.cells().items()}

    # Missing sources reconcile as 0 transactions...
    assert result.row_counts["ghipss"] == {"total": 0, "internal": 0}
    assert result.row_counts["ep_voda"] == {"total": 0, "internal": 0}
    assert cells["E17"] == 0.0 and cells["C20"] == 0.0
    assert cells["E27"] == 0.0 and cells["C28"] == 0.0
    # ...while the staged ones keep their full numbers.
    assert cells["C5"] == pytest.approx(GOLDEN_CELLS["C5"], abs=0.01)
    assert cells["E8"] == pytest.approx(GOLDEN_CELLS["E8"], abs=0.01)

    report_path = tmp_path / "partial_report.xlsx"
    build_report(
        report_path,
        run_date=RUN_DATE,
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    workbook = load_workbook(report_path)
    try:
        # Every sheet still present; missing sources keep live formulas at the
        # template's default letters, which evaluate to 0 over empty sheets.
        assert set(workbook.sheetnames) == EXPECTED_SHEETS
        recon = workbook[RECONCILIATION_SHEET_NAME]
        assert recon["E17"].value == (
            '=SUMIFS(GHIPSS!F:F,GHIPSS!I:I,"success")'
            '+SUMIF(GHIPSS!I:I,"CONFLICT AT GATEWAY",GHIPSS!F:F)'
        )
        assert str(recon["E27"].value).startswith("=-1*SUMIFS('EP Voda- cashout '!I:I")
        assert str(recon["C5"].value).startswith("=SUMIFS(Interpay!R:R")
        ghipss_sheet = workbook[SHEET_NAMES[SourceKey.GHIPSS]]
        assert ghipss_sheet["A2"].value == "No transactions for this source on the run date"
    finally:
        workbook.close()
