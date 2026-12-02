"""Compare generated Merchant & OVA layouts against local NEw templte workbooks.

Skips when the template xlsx files are absent (local references, not committed).
Summary is generated with as_of=08:00 for this comparison only; production
window remains midnight→as_of.

Template markers are read via zip/XML (full openpyxl load of these workbooks is
too slow because of large source tabs).
"""

from __future__ import annotations

import re
import zipfile
from datetime import date, datetime
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from app.core.config import Settings
from app.revenue_assurance.ova_summary_builder import (
    OVA_SHEET_ORDER,
    build_merchant_ova_report,
)
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import (
    REPORT_KIND_STATUS_UPDATE,
    REPORT_KIND_SUMMARY,
    SourceKey,
)
from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from tests.fixtures.reconciliation.builders import write_fixture_set

ROOT = Path(__file__).resolve().parents[2] / "NEw templte"
STATUS_TEMPLATE = ROOT / "Status update report 17.11.2026.xlsx"
SUMMARY_TEMPLATE = ROOT / "SUMMARY REPORT NEW TEMPLATE CURRENT.xlsx"

RUN_DATE = date(2026, 8, 10)
AS_OF_8AM = datetime(2026, 8, 10, 8, 0, 0)
AS_OF_END = datetime(2026, 8, 10, 23, 59, 59)

_NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
_COL_D = 4  # 1-based


def _col_letters_to_index(cell_ref: str) -> int:
    letters = re.match(r"[A-Z]+", cell_ref)
    assert letters is not None
    value = 0
    for ch in letters.group(0):
        value = value * 26 + (ord(ch) - 64)
    return value


def _shared_strings(zf: zipfile.ZipFile) -> list[str]:
    root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    out: list[str] = []
    for item in root.findall("m:si", _NS):
        texts = [node.text or "" for node in item.findall(".//m:t", _NS)]
        out.append("".join(texts))
    return out


def _cell_text(
    cell: ET.Element,
    strings: list[str],
) -> str | None:
    formula = cell.find("m:f", _NS)
    if formula is not None and (formula.text or "").strip():
        return f"={formula.text}" if not formula.text.startswith("=") else formula.text
    raw = cell.find("m:v", _NS)
    if raw is None or raw.text is None:
        return None
    if cell.attrib.get("t") == "s":
        return strings[int(raw.text)]
    return raw.text


def _template_summary_markers(path: Path) -> dict[str, object]:
    """Extract summary-sheet layout markers without loading the whole workbook."""
    with zipfile.ZipFile(path) as zf:
        strings = _shared_strings(zf)
        sheet = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
        values: dict[tuple[int, int], str] = {}
        for cell in sheet.findall(".//m:c", _NS):
            ref = cell.attrib.get("r", "")
            row_match = re.search(r"(\d+)$", ref)
            if not row_match:
                continue
            row_idx = int(row_match.group(1))
            col_idx = _col_letters_to_index(ref)
            text = _cell_text(cell, strings)
            if text is not None:
                values[(row_idx, col_idx)] = text

        header_row = next(row for row in range(1, 80) if values.get((row, _COL_D)) == "Airteltigo")
        in_row = header_row + 2
        out_row = header_row + 3
        usage_row = header_row + 8
        var_row = header_row + 9
        merges = [node.attrib.get("ref", "") for node in sheet.findall(".//m:mergeCell", _NS)]
        return {
            "b4": values.get((4, 2)),
            "c4": values.get((4, 3)),
            "b6": values.get((6, 2)),
            "c6": values.get((6, 3)),
            "d6": values.get((6, 4)),
            "header_row": header_row,
            "transfer_in": values.get((in_row, 2)),
            "variance": values.get((var_row, 2)),
            "title_merge": "B3:H3" in merges,
            "out_merge": f"B{out_row}:B{header_row + 5}" in merges,
            "i8": values.get((8, 9)),
            "i9": values.get((9, 9)),
            "i10": values.get((10, 9)),
            "i12": values.get((12, 9)),
            "f_in": values.get((in_row, 6)),
            "g_in": values.get((in_row, 7)),
            "h_in": values.get((in_row, 8)),
            "e_out": values.get((out_row, 5)),
            "d_usage": values.get((usage_row, 4)),
            "e_var": values.get((var_row, 5)),
        }


def _assert_generated_chrome(sheet: Worksheet) -> None:
    assert sheet.sheet_view.showGridLines is False
    assert sheet["B3"].font.name == "Aptos Narrow"
    assert sheet["B3"].font.size == 11
    assert sheet["B3"].font.bold is True
    assert "B3:H3" in [str(r) for r in sheet.merged_cells.ranges]
    assert sheet["B4"].value == "Status"
    assert sheet["C4"].value == "SUCCESS"
    assert sheet["B6"].value == "Row Labels"
    assert sheet["C6"].value == "Count of OVA Name"
    assert sheet["D6"].value == "Sum of Amount Fcy"


def _assert_ova_block(sheet: Worksheet, header_row: int) -> None:
    assert sheet[f"D{header_row}"].value == "Airteltigo"
    assert sheet[f"B{header_row + 2}"].value == "TRANSFER IN"
    assert sheet[f"B{header_row + 3}"].value == "TRANSFER OUT"
    assert sheet[f"B{header_row + 9}"].value == "VARIANCE"
    merge = f"B{header_row + 3}:B{header_row + 5}"
    assert merge in [str(r) for r in sheet.merged_cells.ranges]


def _assert_generated_bp_formulas(sheet: Worksheet) -> None:
    assert sheet["I7"].value == 0
    assert 'SUMIFS(BP!AW:AW,BP!E:E,"DEBIT"' in str(sheet["I8"].value)
    assert 'BP!M:M,"BLUPAY"' in str(sheet["I8"].value)
    assert 'BP!I:I,"BLUPAY"' in str(sheet["I9"].value)
    assert sheet["I12"].value == "=SUM(BP!Y:Y)"
    assert sheet["I10"].value == "=I7+I8+I9-I12"


def _norm_formula(value: object) -> str:
    text = str(value or "").strip()
    return text[1:] if text.startswith("=") else text


def _assert_curated_formula_parity(
    gen: Worksheet, markers: dict[str, object], header_row: int
) -> None:
    """Generated formulas must match template text for curated BP + OVA anchors."""
    assert _norm_formula(gen["I8"].value) == _norm_formula(markers["i8"])
    assert _norm_formula(gen["I9"].value) == _norm_formula(markers["i9"])
    assert _norm_formula(gen["I10"].value) == _norm_formula(markers["i10"])
    assert _norm_formula(gen["I12"].value) == _norm_formula(markers["i12"])

    in_row = header_row + 2
    out_row = header_row + 3
    usage_row = header_row + 8
    var_row = header_row + 9
    assert _norm_formula(gen[f"F{in_row}"].value) == _norm_formula(markers["f_in"])
    assert _norm_formula(gen[f"G{in_row}"].value) == _norm_formula(markers["g_in"])
    assert _norm_formula(gen[f"H{in_row}"].value) == _norm_formula(markers["h_in"])
    assert _norm_formula(gen[f"E{out_row}"].value) == _norm_formula(markers["e_out"])
    assert _norm_formula(gen[f"D{usage_row}"].value) == _norm_formula(markers["d_usage"])
    assert _norm_formula(gen[f"E{var_row}"].value) == _norm_formula(markers["e_var"])

    # Intentional diffs vs templates: openings / F–H closings stay analyst placeholders.
    open_row = header_row + 1
    close_row = header_row + 6
    for letter in "DEFGH":
        assert gen[f"{letter}{open_row}"].value == 0
    for letter in "FGH":
        assert gen[f"{letter}{close_row}"].value == 0


def _build_generated(tmp_path: Path, *, kind: str, as_of: datetime) -> Path:
    incoming = tmp_path / f"incoming_{kind}"
    incoming.mkdir()
    staged = {SourceKey(key): path for key, path in write_fixture_set(incoming).items()}
    result = reconcile_files(staged, Settings(), run_date=RUN_DATE)
    path = tmp_path / f"{kind}_layout.xlsx"
    build_merchant_ova_report(
        path,
        kind=kind,  # type: ignore[arg-type]
        run_date=RUN_DATE,
        as_of=as_of,
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        flags=result.flags,
        lines=result.lines,
    )
    return path


def test_status_layout_matches_status_template(tmp_path: Path) -> None:
    if not STATUS_TEMPLATE.is_file():
        pytest.skip("Status update template xlsx not present under NEw templte/")

    markers = _template_summary_markers(STATUS_TEMPLATE)
    assert markers["b4"] == "Status"
    assert markers["c4"] == "SUCCESS"
    assert markers["b6"] == "Row Labels"
    assert markers["header_row"] == 33
    assert markers["transfer_in"] == "TRANSFER IN"
    assert markers["variance"] == "VARIANCE"
    assert markers["title_merge"] is True
    assert markers["out_merge"] is True

    generated_path = _build_generated(tmp_path, kind=REPORT_KIND_STATUS_UPDATE, as_of=AS_OF_END)
    generated_wb = load_workbook(generated_path)
    try:
        gen = generated_wb["summary"]
        assert generated_wb.sheetnames[: len(OVA_SHEET_ORDER)] == list(OVA_SHEET_ORDER)
        _assert_generated_chrome(gen)
        _assert_ova_block(gen, 33)
        assert gen["B42"].value == "VARIANCE"
        _assert_generated_bp_formulas(gen)
        _assert_curated_formula_parity(gen, markers, 33)
        # No live Excel pivot cache in generated workbooks.
        assert "xl/pivotCache" not in zipfile.ZipFile(generated_path).namelist()
    finally:
        generated_wb.close()


def test_summary_layout_matches_current_template_at_8am(tmp_path: Path) -> None:
    """Layout compare only — Summary as_of fixed at 8AM for this test."""
    if not SUMMARY_TEMPLATE.is_file():
        pytest.skip("SUMMARY CURRENT template xlsx not present under NEw templte/")

    markers = _template_summary_markers(SUMMARY_TEMPLATE)
    assert markers["b4"] == "Status"
    assert markers["c4"] == "SUCCESS"
    assert markers["b6"] == "Row Labels"
    assert markers["header_row"] == 32
    assert markers["transfer_in"] == "TRANSFER IN"
    assert markers["variance"] == "VARIANCE"
    assert markers["title_merge"] is True
    assert markers["out_merge"] is True

    generated_path = _build_generated(tmp_path, kind=REPORT_KIND_SUMMARY, as_of=AS_OF_8AM)
    generated_wb = load_workbook(generated_path)
    try:
        gen = generated_wb["summary"]
        assert generated_wb.sheetnames[: len(OVA_SHEET_ORDER)] == list(OVA_SHEET_ORDER)
        _assert_generated_chrome(gen)
        _assert_ova_block(gen, 32)
        assert gen["B41"].value == "VARIANCE"
        assert "8AM" in str(gen["B3"].value)
        _assert_generated_bp_formulas(gen)
        _assert_curated_formula_parity(gen, markers, 32)
        assert "xl/pivotCache" not in zipfile.ZipFile(generated_path).namelist()
    finally:
        generated_wb.close()
