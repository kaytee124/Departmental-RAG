"""Join-key semantics per counterparty (brief §2.1) — esp. AR keying off the ref."""

from __future__ import annotations

from decimal import Decimal

from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.matching.engine import build_interpay_indexes, match_source
from app.revenue_assurance.matching.join_keys import (
    INDEX_REF_NUMBER,
    INDEX_SYSTEM_TRANS_ID,
    JOIN_SPECS,
)
from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey


def ip_row(
    row_number: int,
    trans_id: str | None,
    ref: str | None,
    status: str = "success",
    amount: str = "10",
) -> InterpayRow:
    return InterpayRow(
        row_number=row_number,
        system_trans_id=trans_id,
        ref_number=ref,
        status=status,
        status_raw=status,
        net_to_customer=Decimal(amount),
        ova_name=None,
    )


def cp_row(
    source: SourceKey,
    row_number: int,
    key: str | None,
    status: str | None = "success",
    amount: str | None = "10",
) -> CounterpartyRow:
    return CounterpartyRow(
        source=source,
        row_number=row_number,
        key=key,
        status=status,
        status_raw=status,
        amount=Decimal(amount) if amount is not None else None,
    )


def flags_of(outcome, flag_type: FlagType) -> list:
    return [f for f in outcome.flags if f.flag is flag_type]


def test_spec_lockin_matches_brief_table():
    # Interpush joins on System Trans ID ONLY — the template's dead "interpush"
    # check column (XLOOKUP off Interpay Ref Number) matched zero rows.
    assert JOIN_SPECS[SourceKey.INTERPUSH].interpay_indexes == (INDEX_SYSTEM_TRANS_ID,)
    # Interpush's key is the real export's UNNAMED column C (synthetic _col_3).
    assert JOIN_SPECS[SourceKey.INTERPUSH].counterparty_key_header == "_col_3"
    # AR keys off Interpay Ref Number — NOT System Trans ID.
    assert JOIN_SPECS[SourceKey.AR_AIRTELTIGO].interpay_indexes == (INDEX_REF_NUMBER,)
    # EP Remit's counterparty header is literally the misspelled "ternal id".
    assert JOIN_SPECS[SourceKey.EP_REMIT].counterparty_key_header == "ternal id"
    # Comparison capabilities (§2.2).
    ghipss = JOIN_SPECS[SourceKey.GHIPSS]
    assert (ghipss.compare_status, ghipss.compare_amount) == (False, False)
    tcs = JOIN_SPECS[SourceKey.TCS]
    assert (tcs.compare_status, tcs.compare_amount) == (True, False)
    ar = JOIN_SPECS[SourceKey.AR_AIRTELTIGO]
    assert (ar.compare_status, ar.compare_amount) == (True, False)


def test_ar_matches_on_ref_number_not_system_trans_id():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", "R1")])

    matched = match_source(
        SourceKey.AR_AIRTELTIGO, [cp_row(SourceKey.AR_AIRTELTIGO, 2, "R1")], by_trans, by_ref
    )
    assert flags_of(matched, FlagType.MISSING_IN_INTERPAY) == []
    assert matched.matched_interpay_rows == {2}

    # The same value only present as System Trans ID must NOT match for AR.
    unmatched = match_source(
        SourceKey.AR_AIRTELTIGO, [cp_row(SourceKey.AR_AIRTELTIGO, 2, "T1")], by_trans, by_ref
    )
    assert len(flags_of(unmatched, FlagType.MISSING_IN_INTERPAY)) == 1


def test_interpush_matches_only_on_system_trans_id():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", "R1")])

    via_trans = match_source(
        SourceKey.INTERPUSH, [cp_row(SourceKey.INTERPUSH, 2, "T1")], by_trans, by_ref
    )
    assert flags_of(via_trans, FlagType.MISSING_IN_INTERPAY) == []

    # A key present only as an Interpay Ref Number must NOT match — that was
    # the template's dead "interpush" column, which matched zero rows.
    via_ref = match_source(
        SourceKey.INTERPUSH, [cp_row(SourceKey.INTERPUSH, 2, "R1")], by_trans, by_ref
    )
    assert len(flags_of(via_ref, FlagType.MISSING_IN_INTERPAY)) == 1

    neither = match_source(
        SourceKey.INTERPUSH, [cp_row(SourceKey.INTERPUSH, 2, "ZZZ")], by_trans, by_ref
    )
    assert len(flags_of(neither, FlagType.MISSING_IN_INTERPAY)) == 1


def test_system_trans_id_sources_do_not_fall_back_to_ref():
    by_trans, by_ref = build_interpay_indexes([ip_row(2, "T1", "R1")])
    for source in (
        SourceKey.INTERPUSH,
        SourceKey.EP_REMIT,
        SourceKey.EP_VODA,
        SourceKey.GHIPSS,
        SourceKey.TCS,
    ):
        outcome = match_source(source, [cp_row(source, 2, "R1", status=None)], by_trans, by_ref)
        assert len(flags_of(outcome, FlagType.MISSING_IN_INTERPAY)) == 1, source
