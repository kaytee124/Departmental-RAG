"""Status normalization per source (brief §2.5).

Decoded status codes are simple, reviewable maps — the parts most likely to
need a small addition later without touching the matching engine.

Conservative rule: if a raw status cannot be confidently normalized, return
None and the engine will not raise a STATUS_MISMATCH for that row.
"""

from __future__ import annotations

from app.revenue_assurance.schemas import SourceKey

STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"

# TCS Final Action Code (verified against the real workbook): 0 = success
# (the template's E23 SUMIFS filters TCS!H:H on "0"); 100 or 999 = failed
# (the template's E24 wrote out 999; 100 extended symmetrically).
TCS_SUCCESS_CODE = "0"
TCS_FAILED_CODES = {"100", "999"}

# AR transfer_Status: TS = Transfer Successful, TF = Transfer Failed.
AR_STATUS_MAP = {"TS": STATUS_SUCCESS, "TF": STATUS_FAILED}

_SUCCESS_MARKERS = ("success", "complet")
_FAILED_MARKERS = ("fail",)


def normalize_generic(raw: object) -> str | None:
    """Substring normalization for free-text statuses (Interpay/Interpush/EP Remit/EP Voda)."""
    if raw is None:
        return None
    text = str(raw).strip().lower()
    if not text:
        return None
    if any(marker in text for marker in _SUCCESS_MARKERS):
        return STATUS_SUCCESS
    if any(marker in text for marker in _FAILED_MARKERS):
        return STATUS_FAILED
    return None


def normalize_tcs(raw: object) -> str | None:
    if raw is None:
        return None
    code = str(raw).strip()
    if code.endswith(".0"):
        code = code[:-2]
    if code == TCS_SUCCESS_CODE:
        return STATUS_SUCCESS
    if code in TCS_FAILED_CODES:
        return STATUS_FAILED
    # Unknown TCS codes stay unknown — don't invent statuses.
    return None


def normalize_ar(raw: object) -> str | None:
    if raw is None:
        return None
    return AR_STATUS_MAP.get(str(raw).strip().upper())


def normalize_status(source: SourceKey, raw: object) -> str | None:
    if source is SourceKey.TCS:
        return normalize_tcs(raw)
    if source is SourceKey.AR_AIRTELTIGO:
        return normalize_ar(raw)
    return normalize_generic(raw)
