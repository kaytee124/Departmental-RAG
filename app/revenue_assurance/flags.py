"""Flag taxonomy for the RA cashout reconciliation engine (brief §3).

Six flag types, each traced to a real formula or confirmed example in
CASHOUT RECON 10.08.2026.xlsx, plus CONFLICT_AT_GATEWAY for weekly runs
(GHIPSS rows whose Interpay status is CONFLICT AT GATEWAY are filed on
Sheet1 instead of being counted). Date is deliberately NOT a comparison
field. (BALANCE_VARIANCE was removed with the SUMMARY sheet / OVA balance scope.)
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class FlagType(StrEnum):
    STATUS_MISMATCH = "STATUS_MISMATCH"
    AMOUNT_MISMATCH = "AMOUNT_MISMATCH"
    MISSING_IN_INTERPAY = "MISSING_IN_INTERPAY"
    MISSING_IN_COUNTERPARTY = "MISSING_IN_COUNTERPARTY"
    DUPLICATE = "DUPLICATE"
    CONTROL_TOTAL_MISMATCH = "CONTROL_TOTAL_MISMATCH"
    CONFLICT_AT_GATEWAY = "CONFLICT_AT_GATEWAY"


@dataclass
class FlagRecord:
    """One flagged discrepancy. `remarks` is free text for RA staff annotation.

    ``amount`` is the transaction amount as text (Decimal-safe) when the engine
    knows it — counterparty amount for forward flags, Interpay Net To Customer
    for reverse flags — so Layer 2 can list flagged transactions with values.
    """

    flag: FlagType
    detail: str
    source: str | None = None
    key: str | None = None
    row_number: int | None = None
    remarks: str = ""
    amount: str | None = None

    def to_dict(self) -> dict[str, str | int | None]:
        return {
            "flag": self.flag.value,
            "detail": self.detail,
            "source": self.source,
            "key": self.key,
            "row_number": self.row_number,
            "remarks": self.remarks,
            "amount": self.amount,
        }
