"""Sheet1 omits presence misses that already exist on another file."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.matching.engine import (
    all_interpay_ids,
    build_interpay_indexes,
    collect_ova_keys_by_source,
    match_source,
    missing_in_counterparty_flags,
    sheet1_drop_missing_in_interpay,
    sheet1_skip_interpay_missing,
)
from app.revenue_assurance.parsers import interpay
from app.revenue_assurance.recon_lines import compute_recon_lines
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.schemas import COUNTERPARTY_SOURCES, FLAGS_SHEET_NAME, SourceKey
from openpyxl import load_workbook

from tests.unit.test_flag_taxonomy import OVA_MAP, cp_row, ip_row


def _outcomes(
    rows_by_source: dict[SourceKey, list],
    interpay_rows: list,
) -> dict:
    by_trans, by_ref = build_interpay_indexes(interpay_rows)
    return {
        source: match_source(source, rows_by_source.get(source, []), by_trans, by_ref)
        for source in COUNTERPARTY_SOURCES
    }


def _sheet_values(path: Path) -> set[str]:
    workbook = load_workbook(path)
    try:
        sheet = workbook[FLAGS_SHEET_NAME]
        return {
            str(cell.value) for row in sheet.iter_rows() for cell in row if cell.value is not None
        }
    finally:
        workbook.close()


def _write_report(tmp_path: Path, interpay_rows: list, outcomes: dict, flags: list) -> Path:
    lines, control = compute_recon_lines(interpay_rows, outcomes, OVA_MAP)
    path = tmp_path / "report.xlsx"
    build_report(
        path,
        run_date=date(2026, 8, 10),
        interpay_rows=interpay_rows,
        outcomes=outcomes,
        lines=lines,
        flags=[*flags, *control],
    )
    return path


def test_interpay_miss_found_on_ghipss_is_skipped_for_sheet1() -> None:
    ledger = ip_row(2, "111", ova="Ep Vodafone")
    ghipss = [cp_row(SourceKey.GHIPSS, 2, "111")]
    outcomes = _outcomes({SourceKey.GHIPSS: ghipss}, [ledger])
    flags = missing_in_counterparty_flags([ledger], outcomes, OVA_MAP)
    assert [record.flag for record in flags] == [FlagType.MISSING_IN_COUNTERPARTY]
    assert flags[0].source == "ep_voda"
    ova_keys = collect_ova_keys_by_source(outcomes)
    assert sheet1_skip_interpay_missing(ledger, ova_keys) is True


def test_true_interpay_miss_is_not_skipped() -> None:
    ledger = ip_row(2, "222", ova="Ep Vodafone")
    outcomes = _outcomes({}, [ledger])
    ova_keys = collect_ova_keys_by_source(outcomes)
    assert sheet1_skip_interpay_missing(ledger, ova_keys) is False


def test_ghipss_key_matching_interpay_ref_drops_missing_in_interpay() -> None:
    ledger = ip_row(2, "AAA")
    ghipss_row = cp_row(SourceKey.GHIPSS, 2, "REF-AAA")
    outcomes = _outcomes({SourceKey.GHIPSS: [ghipss_row]}, [ledger])
    assert FlagType.MISSING_IN_INTERPAY in outcomes[SourceKey.GHIPSS].row_flags[2]
    assert sheet1_drop_missing_in_interpay(
        ghipss_row,
        ova_keys=collect_ova_keys_by_source(outcomes),
        interpay_ids=all_interpay_ids([ledger]),
    )


def test_ghipss_key_matching_transaction_id_drops_missing_in_interpay() -> None:
    ledger = ip_row(2, "AAA")
    ledger.raw = {interpay.TRANSACTION_ID_HEADER: "TX9"}
    ghipss_row = cp_row(SourceKey.GHIPSS, 2, "TX9")
    outcomes = _outcomes({SourceKey.GHIPSS: [ghipss_row]}, [ledger])
    assert FlagType.MISSING_IN_INTERPAY in outcomes[SourceKey.GHIPSS].row_flags[2]
    assert sheet1_drop_missing_in_interpay(
        ghipss_row,
        ova_keys=collect_ova_keys_by_source(outcomes),
        interpay_ids=all_interpay_ids([ledger]),
    )


def test_sheet1_omits_voda_labelled_interpay_row_found_on_ghipss(tmp_path: Path) -> None:
    found = ip_row(2, "111", ova="Ep Vodafone")
    found.raw = {
        interpay.TRANSACTION_ID_HEADER: "111",
        interpay.SYSTEM_TRANS_ID_HEADER: 111,
        interpay.REF_NUMBER_HEADER: "REF-111",
        "OVA Name": "Ep Vodafone",
    }
    true_miss = ip_row(3, "222", ova="Ep Vodafone")
    true_miss.raw = {
        interpay.TRANSACTION_ID_HEADER: "222",
        interpay.SYSTEM_TRANS_ID_HEADER: 222,
        interpay.REF_NUMBER_HEADER: "REF-222",
        "OVA Name": "Ep Vodafone",
    }
    interpay_rows = [found, true_miss]
    ghipss = [cp_row(SourceKey.GHIPSS, 2, "111")]
    ghipss[0].raw = {"Reference": 111}
    outcomes = _outcomes({SourceKey.GHIPSS: ghipss}, interpay_rows)
    reverse = missing_in_counterparty_flags(interpay_rows, outcomes, OVA_MAP)
    flags = [record for outcome in outcomes.values() for record in outcome.flags]
    flags.extend(reverse)
    assert any(
        record.flag is FlagType.MISSING_IN_COUNTERPARTY and record.key == "111" for record in flags
    )
    values = _sheet_values(_write_report(tmp_path, interpay_rows, outcomes, flags))
    assert "111" not in values
    assert "222" in values


def test_sheet1_omits_ghipss_row_whose_key_is_interpay_ref(tmp_path: Path) -> None:
    ledger = ip_row(2, "AAA")
    ledger.raw = {
        interpay.SYSTEM_TRANS_ID_HEADER: "AAA",
        interpay.REF_NUMBER_HEADER: "REF-AAA",
    }
    ghipss_row = cp_row(SourceKey.GHIPSS, 2, "REF-AAA")
    ghipss_row.raw = {"Reference": "REF-AAA"}
    interpay_rows = [ledger]
    outcomes = _outcomes({SourceKey.GHIPSS: [ghipss_row]}, interpay_rows)
    flags = [record for outcome in outcomes.values() for record in outcome.flags]
    assert any(record.flag is FlagType.MISSING_IN_INTERPAY for record in flags)
    values = _sheet_values(_write_report(tmp_path, interpay_rows, outcomes, flags))
    assert "REF-AAA" not in values
