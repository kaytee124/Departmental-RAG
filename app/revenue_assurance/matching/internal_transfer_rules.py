"""Internal/float-account transfer exclusions (brief §2.3 / §2.4).

Internal rows are excluded from Interpay matching entirely (never attempted),
so they can never produce a MISSING_IN_INTERPAY flag.

- Interpush: a row is internal when `To name` matches a known internal name
  (config list: Interpush OVA, Blupay, Emergent Remittance — case-insensitive).
  `From name` = "Interpush OVA" is the NORMAL case for real payouts and must
  never be used as the signal.
- EP Voda: a row is internal when `Reason Type` contains "funds transfer"
  (case-insensitive). Rows with no Withdrawn amount (the Paid In side of a
  Telecel account statement) are also excluded — they are not cashouts.
- AR (AirtelTigo): MERCHPAY rows are discarded; CASHIN, ROLLBACK, CCPREQ,
  and any other service_type stay on the sheet and go through matching.
  Reconciliation E34 still totals cashin + TS only.
- EP Remit: no internal rule yet (open question 11.6 — zero real rows seen).
"""

from __future__ import annotations

from app.revenue_assurance.parsers import ar_airteltigo, ep_voda
from app.revenue_assurance.parsers.base import first_value, get_value, to_decimal, to_text
from app.revenue_assurance.schemas import SourceKey

INTERPUSH_TO_NAME_HEADER = "To name"
EP_VODA_REASON_HEADER = "Reason Type"
PAID_IN_HEADER = "Paid In"
PAID_IN_REMARK = "Paid In row — not part of cashout recon"
AR_MERCHPAY = ar_airteltigo.SERVICE_MERCHPAY


def is_internal_interpush(to_name: object, internal_names_lower: list[str]) -> bool:
    if to_name is None:
        return False
    return str(to_name).strip().lower() in internal_names_lower


def is_internal_ep_voda(reason_type: object, internal_substring_lower: str) -> bool:
    if reason_type is None or not internal_substring_lower:
        return False
    return internal_substring_lower in str(reason_type).strip().lower()


def classify_internal(
    source: SourceKey,
    raw: dict[str, object],
    *,
    interpush_internal_names_lower: list[str],
    ep_voda_reason_substring_lower: str,
) -> tuple[bool, str]:
    """Return (is_internal, reason). Interpush, EP Voda, and AR have rules today."""
    if source is SourceKey.INTERPUSH:
        to_name = raw.get(INTERPUSH_TO_NAME_HEADER)
        if is_internal_interpush(to_name, interpush_internal_names_lower):
            return True, f"Internal transfer (To name = {to_name})"
    elif source is SourceKey.EP_VODA:
        reason = raw.get(EP_VODA_REASON_HEADER)
        if is_internal_ep_voda(reason, ep_voda_reason_substring_lower):
            return True, f"Internal transfer (Reason Type = {reason})"
        withdrawn = to_decimal(get_value(raw, ep_voda.AMOUNT_HEADER))
        paid_in = to_decimal(get_value(raw, PAID_IN_HEADER))
        if withdrawn is None and paid_in is not None:
            return True, PAID_IN_REMARK
    elif source is SourceKey.AR_AIRTELTIGO:
        if ar_airteltigo.service_type(raw) == AR_MERCHPAY:
            service = to_text(first_value(raw, ar_airteltigo.SERVICE_TYPE_HEADERS))
            return True, f"{service} row — not part of cashout recon"
    return False, ""


def apply_internal_rules(rows: list, settings) -> None:
    """Mark internal rows in place using the config-driven lists."""
    names = settings.recon_interpush_internal_list()
    substring = settings.recon_ep_voda_internal_reason_substring.strip().lower()
    for row in rows:
        internal, reason = classify_internal(
            row.source,
            row.raw,
            interpush_internal_names_lower=names,
            ep_voda_reason_substring_lower=substring,
        )
        row.internal = internal
        row.internal_reason = reason
