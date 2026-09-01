"""Per-counterparty join keys and comparison capabilities (brief §2.1 / §2.2).

Every join below was verified against the real workbook two ways: the
analyst's own check-column XLOOKUP formulas, and empirical value overlap
between the columns themselves.

- Interpush, EP Remit, GHIPSS, TCS and EP Voda all join on Interpay
  **System Trans ID** (the template's check columns look up ``Interpay!C:C``;
  value overlap 96-100% per source).
- AR (AirtelTigo) is the only exception: it keys off **Interpay Ref Number**
  (``XLOOKUP(B:B, AR!M:M, ...)``; ``EXT_TXN_NUMBER`` values match Ref Numbers
  3/3).
- Interpush's counterparty-side key lives in the *unnamed column C* of the
  real export (bare id; 298/300 match System Trans ID); ``External id`` is the
  same id behind a letter prefix (``br209486833``) and is only a key-derivation
  fallback — see parsers/interpush.py. The template's dead ``interpush`` check
  column joined Interpay Ref Number instead and matched ZERO rows — that wrong
  join must not be reproduced, so Interpush gets no ref-number fallback here.
- GHIPSS is presence-only: it has no independent status (its "status" is
  Interpay's own, pulled via lookup), so it can never produce a STATUS_MISMATCH
  or AMOUNT_MISMATCH.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.revenue_assurance.schemas import SourceKey

# Interpay-side index names used by JoinSpec.interpay_indexes.
INDEX_SYSTEM_TRANS_ID = "system_trans_id"
INDEX_REF_NUMBER = "ref_number"


@dataclass(frozen=True)
class JoinSpec:
    counterparty_key_header: str
    interpay_indexes: tuple[str, ...]
    compare_status: bool
    compare_amount: bool


JOIN_SPECS: dict[SourceKey, JoinSpec] = {
    # Key is the unnamed column C (synthetic "_col_3"); the parser derives it
    # with an External-id fallback (br prefix stripped). Joins on System Trans
    # ID ONLY — the template's dead "interpush" column proved the Ref-Number
    # join matches nothing.
    SourceKey.INTERPUSH: JoinSpec(
        counterparty_key_header="_col_3",
        interpay_indexes=(INDEX_SYSTEM_TRANS_ID,),
        compare_status=True,
        compare_amount=True,
    ),
    # Header is literally misspelled "ternal id" in the source export —
    # reproduced as-is per the brief; do not "fix" it.
    SourceKey.EP_REMIT: JoinSpec(
        counterparty_key_header="ternal id",
        interpay_indexes=(INDEX_SYSTEM_TRANS_ID,),
        compare_status=True,
        compare_amount=True,
    ),
    SourceKey.EP_VODA: JoinSpec(
        counterparty_key_header="Reference",
        interpay_indexes=(INDEX_SYSTEM_TRANS_ID,),
        compare_status=True,
        compare_amount=True,
    ),
    SourceKey.GHIPSS: JoinSpec(
        counterparty_key_header="Reference",
        interpay_indexes=(INDEX_SYSTEM_TRANS_ID,),
        compare_status=False,
        compare_amount=False,
    ),
    SourceKey.TCS: JoinSpec(
        counterparty_key_header="Reference Number",
        interpay_indexes=(INDEX_SYSTEM_TRANS_ID,),
        compare_status=True,
        compare_amount=False,
    ),
    SourceKey.AR_AIRTELTIGO: JoinSpec(
        counterparty_key_header="EXT_TXN_NUMBER",
        interpay_indexes=(INDEX_REF_NUMBER,),
        compare_status=True,
        compare_amount=False,
    ),
}
