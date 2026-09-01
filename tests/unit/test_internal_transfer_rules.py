"""Internal-transfer exclusions (brief §2.3 / §2.4) with real-row shaped fixtures."""

from __future__ import annotations

from app.core.config import Settings
from app.revenue_assurance.matching.internal_transfer_rules import (
    PAID_IN_REMARK,
    apply_internal_rules,
    classify_internal,
    is_internal_ep_voda,
    is_internal_interpush,
)
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

INTERNAL_NAMES = ["interpush ova", "blupay", "emergent remittance"]
VODA_SUBSTRING = "funds transfer"


def test_interpush_to_name_list_case_insensitive():
    assert is_internal_interpush("Blupay", INTERNAL_NAMES)
    assert is_internal_interpush("BLUPAY", INTERNAL_NAMES)
    assert is_internal_interpush("  Interpush OVA  ", INTERNAL_NAMES)
    assert is_internal_interpush("Emergent Remittance", INTERNAL_NAMES)
    assert not is_internal_interpush("JOHN DOE", INTERNAL_NAMES)
    assert not is_internal_interpush(None, INTERNAL_NAMES)


def test_interpush_from_name_is_never_the_signal():
    # From name = "Interpush OVA" is the NORMAL case for real payouts.
    raw = {"From name": "Interpush OVA", "To name": "JOHN DOE"}
    internal, _ = classify_internal(
        SourceKey.INTERPUSH,
        raw,
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert internal is False


def test_ep_voda_reason_substring_case_insensitive():
    assert is_internal_ep_voda(
        "Funds Transfer from Working Account to Utility Account", VODA_SUBSTRING
    )
    assert is_internal_ep_voda("FUNDS TRANSFER something", VODA_SUBSTRING)
    assert not is_internal_ep_voda("Organisation Payment to Customer Via API", VODA_SUBSTRING)
    assert not is_internal_ep_voda(None, VODA_SUBSTRING)


def test_ep_voda_mpesa_category_is_not_implemented():
    # Vestigial M-Pesa category deliberately NOT treated as internal.
    internal, _ = classify_internal(
        SourceKey.EP_VODA,
        {"Reason Type": "M-Pesa Payment"},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert internal is False


def test_apply_internal_rules_uses_settings_config():
    settings = Settings()
    rows = [
        CounterpartyRow(
            source=SourceKey.INTERPUSH,
            row_number=2,
            key="X1",
            status="success",
            status_raw="Successful",
            amount=None,
            raw={"To name": "Blupay"},
        ),
        CounterpartyRow(
            source=SourceKey.INTERPUSH,
            row_number=3,
            key="X2",
            status="success",
            status_raw="Successful",
            amount=None,
            raw={"To name": "JANE ROE"},
        ),
        CounterpartyRow(
            source=SourceKey.EP_VODA,
            row_number=2,
            key="Account",
            status="success",
            status_raw="Completed",
            amount=None,
            raw={"Reason Type": "Funds Transfer from Working Account to Utility"},
        ),
        # No rule exists for EP Remit (open Q 11.6) — never internal today.
        CounterpartyRow(
            source=SourceKey.EP_REMIT,
            row_number=2,
            key="X3",
            status="success",
            status_raw="Successful",
            amount=None,
            raw={"To name": "Blupay"},
        ),
    ]
    apply_internal_rules(rows, settings)
    assert [row.internal for row in rows] == [True, False, True, False]
    assert "Blupay" in rows[0].internal_reason


def test_ep_voda_paid_in_row_is_excluded():
    internal, reason = classify_internal(
        SourceKey.EP_VODA,
        {"Reason Type": "Online Payment with USSD", "Withdrawn": None, "Paid In": 19.27},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert internal is True
    assert reason == PAID_IN_REMARK


def test_ep_voda_withdrawn_row_is_not_paid_in():
    internal, _ = classify_internal(
        SourceKey.EP_VODA,
        {
            "Reason Type": "Organisation Payment to Customer Via API",
            "Withdrawn": -224.36,
        },
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert internal is False


def test_ar_merchpay_is_excluded_cashin_is_not():
    merch, merch_reason = classify_internal(
        SourceKey.AR_AIRTELTIGO,
        {"service_type": "MERCHPAY", "transfer_Status": "TS", "approved_value": 0},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert merch is True
    assert "MERCHPAY" in merch_reason

    cashin, _ = classify_internal(
        SourceKey.AR_AIRTELTIGO,
        {"service_type": "CASHIN", "transfer_Status": "TS", "approved_value": 15},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert cashin is False

    rollback, _ = classify_internal(
        SourceKey.AR_AIRTELTIGO,
        {"service_type": "ROLLBACK", "transfer_Status": "TS", "approved_value": 6},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert rollback is False

    ccpreq, _ = classify_internal(
        SourceKey.AR_AIRTELTIGO,
        {"service_type": "CCPREQ", "transfer_Status": "TS", "approved_value": 6},
        interpush_internal_names_lower=INTERNAL_NAMES,
        ep_voda_reason_substring_lower=VODA_SUBSTRING,
    )
    assert ccpreq is False
