"""Weekly GHIPSS rule, AR CHANNEL_DOMAIN export shape, and "which transactions" answers."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from app.core.config import Settings
from app.revenue_assurance.flag_queries import (
    FlagIntent,
    detect_flag_intent,
    mentioned_flag_types,
    render_flag_listing,
    select_flag_records,
)
from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.matching.engine import map_ova_to_source
from app.revenue_assurance.parsers import ar_airteltigo
from app.revenue_assurance.parsers.interpay import parse as parse_interpay
from app.revenue_assurance.recon_lines import is_ip_conflict
from app.revenue_assurance.report_builder import (
    RECON_TITLE_PREFIX,
    RECON_WEEKLY_TITLE_PREFIX,
    _recon_formulas,
    build_report,
)
from app.revenue_assurance.runner import reconcile_files, report_filename
from app.revenue_assurance.schemas import (
    FLAGS_SHEET_NAME,
    RUN_TYPE_DAILY,
    RUN_TYPE_WEEKLY,
    SHEET_NAMES,
    SourceKey,
)
from openpyxl import load_workbook

from tests.fixtures.reconciliation.builders import (
    EXPECTED_FLAGS_SUMMARY,
    EXPECTED_RECON_CELLS,
    EXPECTED_WEEKLY_FLAGS_SUMMARY,
    EXPECTED_WEEKLY_RECON_CELLS,
    INTERPAY_HEADERS,
    NOV_AR_HEADERS,
    NOV_AR_PREAMBLE,
    NOV_AR_ROWS,
    write_fixture_set,
    write_xlsx,
)


def _staged(tmp_path: Path, **kwargs) -> dict[SourceKey, Path]:
    incoming = tmp_path / "incoming"
    incoming.mkdir(exist_ok=True)
    return {SourceKey(k): p for k, p in write_fixture_set(incoming, **kwargs).items()}


def _summary(flags) -> dict[str, int]:
    out = {flag_type.value: 0 for flag_type in FlagType}  # same shape as the runner's
    for flag in flags:
        out[flag.flag.value] += 1
    return out


# --- weekly rule -----------------------------------------------------------


def test_daily_run_is_unchanged(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings(), weekly=False)
    assert result.lines.cells() == {c: pytest.approx(v) for c, v in EXPECTED_RECON_CELLS.items()}
    assert _summary(result.flags) == EXPECTED_FLAGS_SUMMARY


def test_weekly_run_counts_ghipss_success_only_and_files_conflicts(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings(), weekly=True)
    assert result.lines.cells() == {
        c: pytest.approx(v) for c, v in EXPECTED_WEEKLY_RECON_CELLS.items()
    }
    assert _summary(result.flags) == EXPECTED_WEEKLY_FLAGS_SUMMARY

    conflict = [f for f in result.flags if f.flag is FlagType.CONFLICT_AT_GATEWAY]
    assert len(conflict) == 1
    assert conflict[0].source == "ghipss"
    assert conflict[0].key == "9011"
    assert float(conflict[0].amount) == 5.0
    assert "excluded from the weekly totals" in conflict[0].detail
    # The GHIPSS row is marked so Sheet1 picks it up in the GHIPSS block.
    ghipss = result.outcomes[SourceKey.GHIPSS]
    assert FlagType.CONFLICT_AT_GATEWAY in ghipss.row_flags[conflict[0].row_number]


def test_weekly_formulas_exclude_ghipss_conflicts() -> None:
    daily = _recon_formulas()
    weekly = _recon_formulas(weekly=True)
    assert daily["E17"] != weekly["E17"]
    assert weekly["E17"] == '=SUMIFS(GHIPSS!F:F,GHIPSS!I:I,"success")'
    assert 'Interpay!AA:AA,"<>GHIPSS"' not in daily["C5"]
    assert daily["C5"].count("SUMIFS") == 3  # paid/success + two conflict spellings
    assert weekly["C5"].count('Interpay!AA:AA,"<>GHIPSS"') == 2
    assert weekly["C5"].startswith('=SUMIFS(Interpay!R:R,Interpay!W:W,"paid"')
    # Only C5 / E17 differ between the two rule sets.
    assert {k for k in daily if daily[k] != weekly.get(k)} == {"C5", "E17"}


def test_weekly_report_title_filename_and_sheet1_remark(tmp_path: Path) -> None:
    result = reconcile_files(_staged(tmp_path), Settings(), weekly=True)
    report = tmp_path / "weekly.xlsx"
    build_report(
        report,
        run_date=date(2026, 10, 30),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
        weekly=True,
    )
    workbook = load_workbook(report)
    try:
        recon = workbook["Reconciliation "]
        assert recon["B2"].value == f"{RECON_WEEKLY_TITLE_PREFIX} 30.10.2026"
        assert recon["B2"].value.startswith("WEEKLY " + RECON_TITLE_PREFIX)
        assert recon["E17"].value == '=SUMIFS(GHIPSS!F:F,GHIPSS!I:I,"success")'
        sheet1 = workbook[FLAGS_SHEET_NAME]
        values = [
            str(cell.value) for row in sheet1.iter_rows() for cell in row if cell.value is not None
        ]
        assert any("Conflict at gateway in IP" in v for v in values)
        assert "9011" in values
    finally:
        workbook.close()

    cached = load_workbook(report, data_only=True)
    try:
        recon = cached["Reconciliation "]
        for cell in ("C5", "E17", "C39", "E39"):
            assert recon[cell].value == pytest.approx(EXPECTED_WEEKLY_RECON_CELLS[cell], abs=0.01)
    finally:
        cached.close()

    assert report_filename(date(2026, 10, 30), 7, RUN_TYPE_WEEKLY) == (
        "CASHOUT_RECON_WEEKLY_30_10_2026_run7.xlsx"
    )
    assert report_filename(date(2026, 10, 30), 7, RUN_TYPE_DAILY) == (
        "CASHOUT_RECON_30_10_2026_run7.xlsx"
    )


def test_interpay_conflictatgw_spelling_counts_as_conflict(tmp_path: Path) -> None:
    assert is_ip_conflict("CONFLICT AT GATEWAY")
    assert is_ip_conflict("ConflictAtGW")
    assert not is_ip_conflict("SUCCESS")
    path = write_xlsx(
        tmp_path / "interpay 11_01_2026_to_11_01_2026.xlsx",
        INTERPAY_HEADERS,
        [["R1", 1, "01/11/2026 10:00:00AM", "Un-Paid", "CONFLICTATGW", 7.5, "GHIPSS"]],
    )
    rows = parse_interpay(path)
    assert len(rows) == 1
    assert is_ip_conflict(rows[0].status_raw)


def test_default_ova_map_routes_airtel_to_ar_not_ghipss() -> None:
    ova_map = Settings().recon_ova_source_map()
    assert map_ova_to_source("Airtel", ova_map) is SourceKey.AR_AIRTELTIGO
    assert map_ova_to_source("AirtelTigo", ova_map) is SourceKey.AR_AIRTELTIGO
    assert map_ova_to_source("GHIPSS", ova_map) is SourceKey.GHIPSS
    assert map_ova_to_source("MTN", ova_map) is SourceKey.GHIPSS


# --- AR CHANNEL_DOMAIN_TRANSACTION_REPORT --------------------------------------


def test_ar_channel_domain_export_parses_through_preamble(tmp_path: Path) -> None:
    path = write_xlsx(
        tmp_path / "AR_EXPORT_20261105.xlsx", NOV_AR_HEADERS, NOV_AR_ROWS, preamble=NOV_AR_PREAMBLE
    )
    rows = ar_airteltigo.parse(path)
    assert [r.key for r in rows] == ["R9", "RB1", "MP1"]
    assert [ar_airteltigo.service_type(r.raw) for r in rows] == ["cashin", "rollback", "merchpay"]
    assert rows[0].status_raw == "TS"
    assert float(rows[0].amount) == 60.0
    # Row numbers stay relative to the detected header (first data row = 2), so the
    # Sheet1 / remarks positions match the template sheet regardless of preamble.
    assert rows[0].row_number == 2


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("CASHIN", "cashin"),
        ("Cash in", "cashin"),
        ("Cash In ", "cashin"),
        ("MERCHPAY", "merchpay"),
        ("Merchant Payment", "merchpay"),
        ("Merchant Payment Single Step", "merchpay"),
        ("ROLLBACK", "rollback"),
        ("RollBack", "rollback"),
        (None, None),
    ],
)
def test_normalize_service_type(raw, expected) -> None:
    assert ar_airteltigo.normalize_service_type(raw) == expected


def test_november_ar_export_lands_on_template_columns_and_e34(tmp_path: Path) -> None:
    staged = _staged(tmp_path, layout="2026-11")
    result = reconcile_files(staged, Settings())
    assert result.lines.cells()["E34"] == pytest.approx(60.0)
    assert _summary(result.flags) == EXPECTED_FLAGS_SUMMARY

    report = tmp_path / "nov.xlsx"
    build_report(
        report,
        run_date=date(2026, 11, 5),
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )
    workbook = load_workbook(report)
    try:
        ar = workbook[SHEET_NAMES[SourceKey.AR_AIRTELTIGO]]
        assert ar["C1"].value == "approved_value"
        assert ar["D1"].value == "service_type"
        assert ar["K1"].value == "transfer_Status"
        assert ar["M1"].value == "EXT_TXN_NUMBER"
        body = {
            (ar[f"D{i}"].value, ar[f"K{i}"].value, ar[f"M{i}"].value)
            for i in range(2, ar.max_row + 1)
        }
        assert ("CASHIN", "TS", "R9") in body
        assert ("ROLLBACK", "TS", "RB1") in body
        assert not any(t == "MERCHPAY" for t, _, _ in body)
        assert ar["C2"].value == 60  # numeric so the E34 SUMIFS can add it
    finally:
        workbook.close()
    cached = load_workbook(report, data_only=True)
    try:
        assert cached["Reconciliation "]["E34"].value == pytest.approx(60.0, abs=0.01)
    finally:
        cached.close()


# --- "which transactions" answers ------------------------------------------------


@pytest.mark.parametrize(
    ("query", "types", "source"),
    [
        ("which transactions showed up as duplicated", [FlagType.DUPLICATE], None),
        ("Which transactions showed up as duplicated?", [FlagType.DUPLICATE], None),
        ("list the rows missing in interpay", [FlagType.MISSING_IN_INTERPAY], None),
        (
            "show me the transactions missing in ghipss",
            [FlagType.MISSING_IN_COUNTERPARTY],
            "ghipss",
        ),
        ("what are the conflict at gateway rows", [FlagType.CONFLICT_AT_GATEWAY], None),
        ("how many status mismatch transactions are there", [FlagType.STATUS_MISMATCH], None),
        (
            "show the mismatched transactions",
            [FlagType.STATUS_MISMATCH, FlagType.AMOUNT_MISMATCH],
            None,
        ),
        ("list all flagged transactions", [], None),
        ("show the duplicate rows on interpush", [FlagType.DUPLICATE], "interpush"),
    ],
)
def test_detect_flag_intent_listing_questions(query, types, source) -> None:
    intent = detect_flag_intent(query)
    assert intent is not None, query
    assert intent.flag_types == types
    assert intent.source == source


@pytest.mark.parametrize(
    "query",
    [
        "what does policy say about duplicates?",
        "why do we have duplicate transactions and what should we do?",
        "Why are transactions missing in Interpay? Write it as a PDF report.",
        "summarise this run",
        "which policy covers escalation?",
        "",
    ],
)
def test_detect_flag_intent_leaves_policy_questions_alone(query) -> None:
    assert detect_flag_intent(query) is None


def test_mentioned_flag_types_without_listing_verb() -> None:
    assert mentioned_flag_types("why do we get duplicates") == [FlagType.DUPLICATE]
    assert mentioned_flag_types("tell me about escalation") == []


def _run(flags, summary=None) -> SimpleNamespace:
    return SimpleNamespace(
        id=42,
        run_date=date(2026, 11, 2),
        flags=flags,
        flags_summary=summary or {},
    )


def test_render_flag_listing_table_and_counts() -> None:
    flags = [
        {
            "flag": "DUPLICATE",
            "detail": "Key 9010 appears 2 times (rows 4, 5)",
            "source": "interpush",
            "key": "9010",
            "row_number": 4,
            "amount": "-10.00",
        },
        {
            "flag": "DUPLICATE",
            "detail": "Key 7 | twice",
            "source": "tcs",
            "key": "7",
            "row_number": 9,
            "amount": "1234.5",
        },
        {
            "flag": "MISSING_IN_INTERPAY",
            "detail": "n/a",
            "source": "ghipss",
            "key": "7777",
            "row_number": 4,
            "amount": "3.00",
        },
    ]
    run = _run(flags, {"DUPLICATE": 2, "MISSING_IN_INTERPAY": 1})
    text, total = render_flag_listing(run, FlagIntent(flag_types=[FlagType.DUPLICATE]))
    assert total == 2
    assert "**Run #42 (2026-11-02) — 2 duplicate**" in text
    assert "| # | Flag | Source | Key | Row | Amount | Detail |" in text
    assert (
        "| 1 | Duplicate | Interpush | 9010 | 4 | -10.00 | Key 9010 appears 2 times (rows 4, 5) |"
        in text
    )
    assert "| 2 | Duplicate | TCS | 7 | 9 | 1,234.50 | Key 7 / twice |" in text  # pipes neutralised
    assert "7777" not in text
    assert "Sheet1" in text

    # Source filter narrows; a miss explains itself instead of returning an empty table.
    text, total = render_flag_listing(
        run, FlagIntent(flag_types=[FlagType.DUPLICATE], source="ghipss")
    )
    assert total == 0
    assert "no duplicate on GHIPSS" in text
    assert "other sources" in text

    # No filter -> everything, with per-type counts.
    text, total = render_flag_listing(run, FlagIntent())
    assert total == 3
    assert "Counts: Duplicate 2, Missing In Interpay 1" in text


def test_render_flag_listing_respects_limit() -> None:
    flags = [
        {"flag": "DUPLICATE", "detail": f"d{i}", "source": "tcs", "key": str(i), "row_number": i}
        for i in range(60)
    ]
    text, total = render_flag_listing(
        _run(flags), FlagIntent(flag_types=[FlagType.DUPLICATE]), limit=10
    )
    assert total == 60
    assert "Showing the first 10 of 60" in text
    assert text.count("| Duplicate |") == 10


def test_persisted_flags_keeps_rare_types_when_capped() -> None:
    from app.revenue_assurance.flags import FlagRecord
    from app.revenue_assurance.runner import persisted_flags

    flags = [
        FlagRecord(FlagType.MISSING_IN_INTERPAY, f"m{i}", source="interpush", key=str(i))
        for i in range(40)
    ]
    flags.append(FlagRecord(FlagType.DUPLICATE, "dup", source="tcs", key="d1"))
    flags.append(FlagRecord(FlagType.CONFLICT_AT_GATEWAY, "cag", source="ghipss", key="c1"))
    flags.append(FlagRecord(FlagType.DUPLICATE, "dup2", source="tcs", key="d2"))

    stored = persisted_flags(flags, limit=10)
    assert len(stored) == 10
    # Rarest first (1 conflict, then 2 duplicates in original order), then the big type.
    assert [r["flag"] for r in stored[:3]] == ["CONFLICT_AT_GATEWAY", "DUPLICATE", "DUPLICATE"]
    assert [r["key"] for r in stored[1:3]] == ["d1", "d2"]
    assert all(r["flag"] == "MISSING_IN_INTERPAY" for r in stored[3:])
    assert [r["key"] for r in stored[3:]] == [str(i) for i in range(7)]  # stable within type
    # No cap -> everything, still rare-first.
    assert len(persisted_flags(flags)) == len(flags)


def test_render_flag_listing_mentions_truncated_storage() -> None:
    flags = [{"flag": "DUPLICATE", "detail": "d", "source": "tcs", "key": "1", "row_number": 1}]
    run = _run(flags, {"DUPLICATE": 9})
    text, total = render_flag_listing(run, FlagIntent(flag_types=[FlagType.DUPLICATE]))
    assert total == 1
    assert "raised 9 such flags but only 1 records are stored" in text


def test_select_flag_records_filters_by_type_and_source() -> None:
    flags = [
        {"flag": "DUPLICATE", "source": "tcs"},
        {"flag": "DUPLICATE", "source": "interpush"},
        {"flag": "AMOUNT_MISMATCH", "source": "ep_voda"},
    ]
    run = _run(flags)
    assert len(select_flag_records(run)) == 3
    assert len(select_flag_records(run, flag_types=[FlagType.DUPLICATE])) == 2
    assert len(select_flag_records(run, flag_types=[FlagType.DUPLICATE], source="tcs")) == 1
    assert select_flag_records(_run(None)) == []
