"""Filename -> source detection, business-date extraction, per-source date parsers."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path

import pytest
from app.core.config import Settings
from app.revenue_assurance.ingestion.source_detector import (
    detect_source,
    extract_business_date,
    is_supported_file,
    scan_incoming,
)
from app.revenue_assurance.parsers import (
    ar_airteltigo,
    ep_remit,
    ep_voda,
    ghipss,
    interpay,
    interpush,
)
from app.revenue_assurance.parsers.base import to_decimal, to_key
from app.revenue_assurance.schemas import SourceKey

from tests.fixtures.reconciliation.builders import (
    EP_REMIT_HEADERS,
    GHIPSS_HEADERS,
    GHIPSS_ROWS,
    INTERPUSH_HEADERS,
    NOV_GHIPSS_HEADERS,
    NOV_GHIPSS_ROWS,
    write_xlsx,
)

PATTERNS = Settings().recon_filename_pattern_map()


def test_detect_source_default_patterns():
    cases = {
        "interpay_10_08_2026.xlsx": SourceKey.INTERPAY,
        "interpush_10_08_2026.xlsx": SourceKey.INTERPUSH,
        "EP_REMIT_10_08_2026.csv": SourceKey.EP_REMIT,
        "ghipss-2026-08-10.xlsx": SourceKey.GHIPSS,
        "GHIPPSS20260805.xlsx": SourceKey.GHIPSS,
        "tcs_10_08_2026.xlsx": SourceKey.TCS,
        "ar_export_10_08_2026.xlsx": SourceKey.AR_AIRTELTIGO,
        "AirtelTigo_dump.xlsx": SourceKey.AR_AIRTELTIGO,
        "epvoda_10_08_2026.xlsx": SourceKey.EP_VODA,
        "Vodafone_20260805.xls": SourceKey.EP_VODA,
    }
    for filename, expected in cases.items():
        assert detect_source(filename, PATTERNS) is expected, filename


def test_detect_source_unknown_returns_none():
    assert detect_source("CASHOUT_RECON_10_08_2026.xlsx", PATTERNS) is None
    assert detect_source("random_notes.xlsx", PATTERNS) is None


def test_extract_business_date_shapes():
    assert extract_business_date("interpay_10_08_2026.xlsx") == date(2026, 8, 10)
    assert extract_business_date("export-2026-08-10.xlsx") == date(2026, 8, 10)
    assert extract_business_date("foo_10-08-2026.csv") == date(2026, 8, 10)
    # Dot dates, as in the real workbook name "CASHOUT RECON 10.08.2026.xlsx".
    assert extract_business_date("interpay 10.08.2026.xlsx") == date(2026, 8, 10)
    assert extract_business_date("GHIPPSS20260805.xlsx") == date(2026, 8, 5)
    assert extract_business_date("Vodafone_20260805.xls") == date(2026, 8, 5)
    # Interpay range exports are month-first: 08_05_2026_to_... is 5 Aug, not 8 May.
    assert extract_business_date("Interpay 08_05_2026_to_08_05_2026 (6).xlsx") == date(2026, 8, 5)
    # Generation timestamps (YYYYMMDDHHMMSS) and trailing _HHMMSS still yield the date part.
    assert extract_business_date("Voda_20261105220321.xlsx") == date(2026, 11, 5)
    assert extract_business_date("GHIPPSS20261105_200253.xlsx") == date(2026, 11, 5)
    assert extract_business_date("300473_tcs_20261105.xlsx") == date(2026, 11, 5)
    # Single-digit day/month dot dates (batch folder names typed by hand).
    assert extract_business_date("recon 6.11.2026.xlsx") == date(2026, 11, 6)
    assert extract_business_date("06.11.2026") == date(2026, 11, 6)
    assert extract_business_date("nodate.xlsx") is None


def test_scan_incoming_latest_file_wins_and_ignores_junk(tmp_path):
    older = write_xlsx(tmp_path / "tcs_10_08_2026.xlsx", ["Reference Number"], [["A"]])
    newer = write_xlsx(tmp_path / "tcs_v2_10_08_2026.xlsx", ["Reference Number"], [["B"]])
    os.utime(older, (1_000_000_000, 1_000_000_000))
    os.utime(newer, (2_000_000_000, 2_000_000_000))
    (tmp_path / "~$tcs_10_08_2026.xlsx").write_bytes(b"excel lock file")
    (tmp_path / "notes_10_08_2026.txt").write_text("not an export")

    staged = scan_incoming(tmp_path, PATTERNS)
    assert set(staged) == {date(2026, 8, 10)}
    assert staged[date(2026, 8, 10)] == {SourceKey.TCS: newer}


def _touch(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x")
    return path


def test_scan_incoming_batch_folder_named_by_date_overrides_file_dates(tmp_path):
    # Real 06.11.2026 drop: exports are stamped 5 Nov (after-midnight generation),
    # Voda carries a 14-digit timestamp, yet the whole folder is one business date.
    batch = tmp_path / "06.11.2026"
    interpay = _touch(batch / "Interpay 11_05_2026_to_11_05_2026.xlsx")
    ghipss = _touch(batch / "GHIPPSS20261105_200253.xlsx")
    voda = _touch(batch / "Voda_20261105220321.xlsx")
    tcs = _touch(batch / "300473_tcs_20261105.xlsx")
    interpush = _touch(batch / "Interpush 2026-11-05_2026-11-05.csv")
    _touch(batch / "notes.txt")

    staged = scan_incoming(tmp_path, PATTERNS)
    assert set(staged) == {date(2026, 11, 6)}
    assert staged[date(2026, 11, 6)] == {
        SourceKey.INTERPAY: interpay,
        SourceKey.GHIPSS: ghipss,
        SourceKey.EP_VODA: voda,
        SourceKey.TCS: tcs,
        SourceKey.INTERPUSH: interpush,
    }


def test_scan_incoming_batch_folder_without_date_uses_interpay_date(tmp_path):
    batch = tmp_path / "batch"
    interpay = _touch(batch / "Interpay 08_17_2026_to_08_17_2026 (3).xlsx")
    ghipss = _touch(batch / "GHIPPSS20260818_084536.xlsx")
    airtel = _touch(batch / "AIRTELTIGO.xlsx")  # no date at all

    staged = scan_incoming(tmp_path, PATTERNS)
    assert set(staged) == {date(2026, 8, 17)}
    assert staged[date(2026, 8, 17)] == {
        SourceKey.INTERPAY: interpay,
        SourceKey.GHIPSS: ghipss,
        SourceKey.AR_AIRTELTIGO: airtel,
    }


def test_scan_incoming_batch_folders_and_loose_files_coexist(tmp_path):
    loose = _touch(tmp_path / "tcs_10_08_2026.xlsx")
    batched = _touch(tmp_path / "11.08.2026" / "tcs_20260811.xlsx")
    (tmp_path / ".hidden").mkdir()
    _touch(tmp_path / ".hidden" / "tcs_12_08_2026.xlsx")
    (tmp_path / "empty_batch").mkdir()

    staged = scan_incoming(tmp_path, PATTERNS)
    assert staged == {
        date(2026, 8, 10): {SourceKey.TCS: loose},
        date(2026, 8, 11): {SourceKey.TCS: batched},
    }


def test_per_source_date_formats():
    assert interpay.parse_export_date("25/02/2026 11:59:47PM") == datetime(2026, 2, 25, 23, 59, 47)
    assert ghipss.parse_export_date("2026-08-10 23:59:53.0") == datetime(2026, 8, 10, 23, 59, 53, 0)
    assert ep_voda.parse_export_date("10/08/2026 23:50:01") == datetime(2026, 8, 10, 23, 50, 1)
    native = datetime(2026, 8, 10, 12, 0, 0)
    assert ar_airteltigo.parse_export_date(native) is native  # native Excel datetimes pass through
    assert interpay.parse_export_date("not a date") is None


def test_key_and_decimal_normalization():
    assert to_key(123456.0) == "123456"  # Excel float artifact
    assert to_key("  ABC-1 ") == "ABC-1"
    assert to_key(None) is None
    assert to_key("000209246812") == "209246812"
    assert to_key(209246812) == "209246812"
    assert to_decimal("1,234.50") == to_decimal(1234.5)
    assert to_decimal("") is None


def test_ep_remit_parser_reads_misspelled_ternal_id_header(tmp_path):
    # Headers: Id, External id, ternal id, Date, Status, Type, Provider category, Amount
    path = write_xlsx(
        tmp_path / "ep_remit_10_08_2026.xlsx",
        EP_REMIT_HEADERS,
        [[1, "brEPR-1", "EPR-1", "10/08/2026 10:00:00", "Successful", "Transfer", "prov", -12.5]],
    )
    rows = ep_remit.parse(path)
    assert len(rows) == 1
    # Keys off "ternal id" — NOT "External id" (which also exists in the sheet).
    assert rows[0].key == "EPR-1"
    assert rows[0].status == "success"
    assert rows[0].amount == to_decimal(-12.5)


def test_ghipss_parser_accepts_november_column_names(tmp_path):
    # 06.11.2026 export: FI Code / FI Name / Amount ("2,500.00" text) instead of
    # Institution Code / Institution Name / Transaction Amount.
    path = write_xlsx(
        tmp_path / "GHIPPSS20261105_200253.xlsx",
        NOV_GHIPSS_HEADERS,
        NOV_GHIPSS_ROWS,
    )
    rows = ghipss.parse(path)
    assert [row.key for row in rows] == ["9006", "9011", "7777"]
    assert [row.amount for row in rows] == [to_decimal(10), to_decimal(5), to_decimal(3)]
    # August names still work unchanged.
    august = write_xlsx(tmp_path / "ghipss_10.08.2026.xlsx", GHIPSS_HEADERS, GHIPSS_ROWS)
    assert [row.amount for row in ghipss.parse(august)] == [row.amount for row in rows]


def test_interpush_parser_parses_november_csv_date_without_seconds():
    assert interpush.parse_export_date("05/11/2026 19:59") == datetime(2026, 11, 5, 19, 59)


def test_interpush_parser_key_from_unnamed_column_with_br_fallback(tmp_path):
    # Headers: Id, External id, <blank>, Date, Status, Type, From name, To name, Amount
    path = write_xlsx(
        tmp_path / "interpush_10.08.2026.xlsx",
        INTERPUSH_HEADERS,
        [
            # Unnamed column C carries the bare id (int) -> primary key path.
            [1, "br209486833", 209486833, "10/08/2026", "Successful", "Transfer", "A", "B", -250],
            # Blank column C -> External id fallback with the "br" prefix stripped.
            [2, "br209487040", None, "10/08/2026", "Successful", "Transfer", "A", "B", -130],
            # No prefix on External id (2 of 300 real rows look like this).
            [3, "209499999", None, "10/08/2026", "Successful", "Transfer", "A", "B", -10],
        ],
    )
    rows = interpush.parse(path)
    assert [row.key for row in rows] == ["209486833", "209487040", "209499999"]
    assert rows[0].amount == to_decimal(-250)


def test_is_supported_includes_legacy_xls():
    assert is_supported_file(Path("Vodafone_20260805.xls")) is True
    assert is_supported_file(Path("notes.txt")) is False
    assert is_supported_file(Path("~$lock.xlsx")) is False


def test_header_probe_skips_interpay_preamble(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "Interpay 08_05_2026_to_08_05_2026.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append([None, None, None, "Cashout Recon"])
    sheet.append(["From Date:", "08/05/2026"])
    sheet.append(["To Date:", "08/05/2026"])
    sheet.append(["Time:", "08:00:26AM"])
    sheet.append([])
    sheet.append(
        [
            "Sr#",
            "Interpay Ref Number",
            "System Trans ID",
            "Transaction Date",
            "Net To Customer",
            "Is Paid",
            "Status",
            "OVA Name",
        ]
    )
    sheet.append(
        [
            1,
            419922871,
            "000209246812",
            "05/08/2026 11:57:20PM",
            1135.44,
            "Paid",
            "SUCCESS",
            "GHIPSS",
        ]
    )
    workbook.save(path)

    rows = interpay.parse(path)
    assert len(rows) == 1
    assert rows[0].system_trans_id == "209246812"
    assert rows[0].ref_number == "419922871"
    assert rows[0].net_to_customer == to_decimal("1135.44")
    assert "System Trans ID" in rows[0].raw


def test_ep_voda_key_from_details_ref_token():
    raw = {
        "Details": "Organisation Payment to 233506961021 - JENNIFER |Ref:    209246660",
        "Withdrawn": -224.36,
        "Transaction Status": "Completed",
    }
    assert ep_voda.derive_key(raw) == "209246660"
    assert ep_voda.derive_key({"Reference": "209111111", "Details": "Ref: 999"}) == "209111111"
    assert ep_voda.derive_key({"Details": "no ref here"}) is None


def test_ep_voda_parser_reads_statement_layout(tmp_path):
    from openpyxl import Workbook

    path = tmp_path / "Vodafone_20260805.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["Account Holder:", "INTERPAY"])
    sheet.append(["Short Code:", "D014000"])
    sheet.append(["Account:", "All Account"])
    sheet.append(["Time Period:", "From", "05/08/2026 00:00:00"])
    sheet.append(["Operator:", "sarthur41"])
    sheet.append(
        [
            "Receipt No.",
            "Completion Time",
            "Initiation Time",
            "Details",
            "Transaction Status",
            "Currency",
            "Paid In",
            "Withdrawn",
            "Balance",
            "Reason Type",
            "Opposite Party",
            "Linked Transaction ID",
        ]
    )
    sheet.append(
        [
            "0000013973152312",
            "05/08/2026 23:58:28",
            "05/08/2026 23:58:28",
            "Merchant Payment received",
            "Completed",
            "GHS",
            19.27,
            None,
            120020.7,
            "Online Payment with USSD",
            "0204477442",
            None,
        ]
    )
    sheet.append(
        [
            "0000013973045722",
            "05/08/2026 23:56:29",
            "05/08/2026 23:56:29",
            "Organisation Payment to 233506961021 |Ref:    209246660",
            "Completed",
            "GHS",
            None,
            -224.36,
            119796.34,
            "Organisation Payment to Customer Via API",
            "233506961021",
            None,
        ]
    )
    workbook.save(path)

    rows = ep_voda.parse(path)
    assert len(rows) == 2
    assert rows[0].amount is None
    assert rows[0].key is None
    assert rows[1].key == "209246660"
    assert rows[1].amount == to_decimal("-224.36")
    assert rows[1].status == "success"


@pytest.mark.skipif(
    not (Path("CASHOUT REPORT FOR 05.08.2026") / "Vodafone_20260805.xls").is_file(),
    reason="sample Vodafone .xls absent",
)
def test_xls_reader_skips_preamble_on_sample_voda():
    from app.revenue_assurance.parsers.base import read_rows

    sample = Path("CASHOUT REPORT FOR 05.08.2026") / "Vodafone_20260805.xls"
    rows = read_rows(sample, header_probes=frozenset({"Withdrawn"}))
    assert rows
    assert "Withdrawn" in rows[0]
    assert "Paid In" in rows[0]
    assert "Transaction Status" in rows[0]
