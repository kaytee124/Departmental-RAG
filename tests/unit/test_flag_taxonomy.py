"""Row-level flag types + guardrails (GHIPSS presence-only, internal rows).

CONTROL_TOTAL_MISMATCH is covered by the recon-lines/integration tests; the
five row-level types live here.
"""

from __future__ import annotations

from decimal import Decimal

from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.matching.engine import (
    build_interpay_indexes,
    map_ova_to_source,
    match_source,
    missing_in_counterparty_flags,
)
from app.revenue_assurance.matching.status_rules import (
    normalize_ar,
    normalize_generic,
    normalize_tcs,
)
from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey

OVA_MAP = {
    "interpush": ["interpush"],
    "ghipss": ["ghipss", "mtn", "airtel", "telecel"],
    "ar_airteltigo": ["airteltigo"],
    "ep_voda": ["voda"],
}


def ip_row(
    row_number: int,
    trans_id: str,
    status: str = "success",
    amount: str = "10",
    ova: str | None = None,
) -> InterpayRow:
    return InterpayRow(
        row_number=row_number,
        system_trans_id=trans_id,
        ref_number=f"REF-{trans_id}",
        status=status,
        status_raw=status,
        net_to_customer=Decimal(amount),
        ova_name=ova,
    )


def cp_row(
    source: SourceKey,
    row_number: int,
    key: str | None,
    status: str | None = "success",
    amount: str | None = "-10",  # negative, like the real exports (sum-to-zero)
    internal: bool = False,
) -> CounterpartyRow:
    return CounterpartyRow(
        source=source,
        row_number=row_number,
        key=key,
        status=status,
        status_raw=status,
        amount=Decimal(amount) if amount is not None else None,
        internal=internal,
    )


def flags_of(flags, flag_type: FlagType) -> list:
    return [f for f in flags if f.flag is flag_type]


def test_status_mismatch():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", status="failed")])
    outcome = match_source(
        SourceKey.INTERPUSH,
        [cp_row(SourceKey.INTERPUSH, 2, "T1", status="success")],
        by_trans,
        by_ref,
    )
    assert len(flags_of(outcome.flags, FlagType.STATUS_MISMATCH)) == 1
    assert outcome.row_flags[2] == [FlagType.STATUS_MISMATCH]


def test_status_unknown_on_either_side_never_flags():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", status="success")])
    outcome = match_source(
        SourceKey.TCS,
        [cp_row(SourceKey.TCS, 2, "T1", status=None, amount=None)],
        by_trans,
        by_ref,
    )
    assert flags_of(outcome.flags, FlagType.STATUS_MISMATCH) == []


def test_amount_mismatch_uses_sum_to_zero_rule():
    # Counterparty amounts are negative; DIF = amount + amt-in-IP must be 0.
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", amount="30")])
    outcome = match_source(
        SourceKey.EP_VODA,
        [cp_row(SourceKey.EP_VODA, 2, "T1", amount="-25")],
        by_trans,
        by_ref,
    )
    mismatches = flags_of(outcome.flags, FlagType.AMOUNT_MISMATCH)
    assert len(mismatches) == 1
    assert "= 5 (expected 0)" in mismatches[0].detail


def test_amount_matching_negative_against_positive_is_clean():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", amount="30")])
    outcome = match_source(
        SourceKey.EP_VODA,
        [cp_row(SourceKey.EP_VODA, 2, "T1", amount="-30")],
        by_trans,
        by_ref,
    )
    assert flags_of(outcome.flags, FlagType.AMOUNT_MISMATCH) == []
    assert outcome.row_matches[2].row_number == 2


def test_missing_in_interpay():
    by_trans, by_ref = build_interpay_indexes([])
    outcome = match_source(
        SourceKey.EP_REMIT, [cp_row(SourceKey.EP_REMIT, 2, "GHOST")], by_trans, by_ref
    )
    assert len(flags_of(outcome.flags, FlagType.MISSING_IN_INTERPAY)) == 1


def test_internal_row_never_missing_in_interpay():
    by_trans, by_ref = build_interpay_indexes([])
    outcome = match_source(
        SourceKey.INTERPUSH,
        [cp_row(SourceKey.INTERPUSH, 2, "X-INT-1", internal=True)],
        by_trans,
        by_ref,
    )
    assert outcome.flags == []
    assert outcome.row_flags == {}


def test_duplicate_within_source_file():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T10")])
    rows = [
        cp_row(SourceKey.INTERPUSH, 2, "T10"),
        cp_row(SourceKey.INTERPUSH, 3, "T10"),
    ]
    outcome = match_source(SourceKey.INTERPUSH, rows, by_trans, by_ref)
    duplicates = flags_of(outcome.flags, FlagType.DUPLICATE)
    assert len(duplicates) == 1
    assert duplicates[0].key == "T10"
    assert FlagType.DUPLICATE in outcome.row_flags[2]
    assert FlagType.DUPLICATE in outcome.row_flags[3]
    # Both rows still matched Interpay — no MISSING_IN_INTERPAY noise.
    assert flags_of(outcome.flags, FlagType.MISSING_IN_INTERPAY) == []


def test_ghipss_never_status_or_amount_mismatch():
    # Interpay failed + amount differs — GHIPSS is presence-only, so no flags.
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", status="failed", amount="99")])
    outcome = match_source(
        SourceKey.GHIPSS,
        [cp_row(SourceKey.GHIPSS, 2, "T1", status=None, amount="10")],
        by_trans,
        by_ref,
    )
    assert outcome.flags == []


def test_missing_in_counterparty_via_ova_map():
    rows = [
        ip_row(2, "T1", ova="Interpush OVA"),  # unmatched -> flag against interpush
        ip_row(3, "T2", ova="Airtel"),  # unmatched -> maps to ghipss
        ip_row(4, "T3", status="failed", ova="Interpush OVA"),  # failed -> skipped
        ip_row(5, "T4", ova="Unknown OVA"),  # unmapped -> skipped
    ]
    by_trans, by_ref = build_interpay_indexes(rows)
    outcomes = {
        source: match_source(source, [], by_trans, by_ref)
        for source in (SourceKey.INTERPUSH, SourceKey.GHIPSS)
    }
    flags = missing_in_counterparty_flags(rows, outcomes, OVA_MAP)
    assert len(flags) == 2
    assert {f.source for f in flags} == {"interpush", "ghipss"}


def test_ova_map_longest_pattern_wins():
    assert map_ova_to_source("AirtelTigo", OVA_MAP) is SourceKey.AR_AIRTELTIGO
    assert map_ova_to_source("Airtel", OVA_MAP) is SourceKey.GHIPSS
    assert map_ova_to_source("Epvodafone OVA", OVA_MAP) is SourceKey.EP_VODA
    assert map_ova_to_source("Something Else", OVA_MAP) is None


def test_status_code_maps():
    assert normalize_tcs(0) == "success"  # the real file's SUMIFS criteria "0"
    assert normalize_tcs("0") == "success"
    assert normalize_tcs("0.0") == "success"
    assert normalize_tcs(999) == "failed"
    assert normalize_tcs("100") == "failed"
    assert normalize_tcs("999.0") == "failed"
    assert normalize_tcs("000") is None  # unknown codes stay unknown
    assert normalize_ar("TS") == "success"
    assert normalize_ar("tf") == "failed"
    assert normalize_ar("XX") is None
    assert normalize_generic("Successful") == "success"
    assert normalize_generic("Completed") == "success"
    assert normalize_generic("FAILED") == "failed"
    assert normalize_generic("Pending") is None
