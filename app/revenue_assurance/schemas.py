"""Domain records and API models for the reconciliation engine."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.revenue_assurance.flags import FlagType


class SourceKey(StrEnum):
    """All reconciliation data sources. Interpay is the master ledger."""

    INTERPAY = "interpay"
    INTERPUSH = "interpush"
    EP_REMIT = "ep_remit"
    GHIPSS = "ghipss"
    TCS = "tcs"
    AR_AIRTELTIGO = "ar_airteltigo"
    EP_VODA = "ep_voda"


COUNTERPARTY_SOURCES: tuple[SourceKey, ...] = (
    SourceKey.INTERPUSH,
    SourceKey.EP_REMIT,
    SourceKey.GHIPSS,
    SourceKey.TCS,
    SourceKey.AR_AIRTELTIGO,
    SourceKey.EP_VODA,
)

# Output sheet names mirror the real workbook's own naming — including the
# trailing spaces it really has on "EP Voda- cashout " and "Reconciliation ".
INTERPAY_SHEET_NAME = "Interpay"
RECONCILIATION_SHEET_NAME = "Reconciliation "
FLAGS_SHEET_NAME = "Sheet1"
SHEET_NAMES: dict[SourceKey, str] = {
    SourceKey.INTERPUSH: "Interpush",
    SourceKey.EP_REMIT: "EP Remit",
    SourceKey.GHIPSS: "GHIPSS",
    SourceKey.TCS: "TCS",
    SourceKey.AR_AIRTELTIGO: "AR",
    SourceKey.EP_VODA: "EP Voda- cashout ",
}


@dataclass
class InterpayRow:
    """One row of the Interpay master ledger."""

    row_number: int
    system_trans_id: str | None
    ref_number: str | None
    status: str | None  # normalized: "success" | "failed" | None
    status_raw: str | None
    net_to_customer: Decimal | None
    ova_name: str | None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class CounterpartyRow:
    """One normalized row from a counterparty export."""

    source: SourceKey
    row_number: int
    key: str | None
    status: str | None  # normalized: "success" | "failed" | None
    status_raw: str | None
    amount: Decimal | None
    internal: bool = False
    internal_reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class SourceMatchOutcome:
    """Forward-matching result for one counterparty."""

    source: SourceKey
    rows: list[CounterpartyRow]
    flags: list[Any]  # list[FlagRecord]
    row_flags: dict[int, list[FlagType]]
    matched_interpay_rows: set[int]
    # counterparty row_number -> the Interpay row it matched (for line items
    # and the per-sheet check columns).
    row_matches: dict[int, InterpayRow] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------


class RunRequest(BaseModel):
    run_date: date | None = Field(
        default=None,
        description="Business date to reconcile; defaults to the latest staged date",
        examples=["2026-08-10"],
    )

    model_config = {"json_schema_extra": {"examples": [{"run_date": "2026-08-10"}]}}


class RunFileOut(BaseModel):
    source_key: str
    original_filename: str
    business_date: date | None

    model_config = {"from_attributes": True}


class RunOut(BaseModel):
    id: int
    run_date: date
    status: str
    trigger: str
    flags_summary: dict[str, int] | None
    totals: dict[str, Any] | None
    error: str | None
    report_available: bool
    created_at: datetime
    completed_at: datetime | None
    files: list[RunFileOut] = Field(default_factory=list)

    model_config = {
        "json_schema_extra": {
            "examples": [
                {
                    "id": 42,
                    "run_date": "2026-08-10",
                    "status": "completed",
                    "trigger": "manual",
                    "flags_summary": {
                        "MISSING_IN_INTERPAY": 3,
                        "MISSING_IN_COUNTERPARTY": 2,
                        "CONTROL_TOTAL_MISMATCH": 1,
                    },
                    "totals": {
                        "reconciliation": {"C5": 420.0, "C40": 90.0},
                        "row_counts": {"interpay": {"total": 12, "internal": 0}},
                    },
                    "error": None,
                    "report_available": True,
                    "created_at": "2026-08-10T12:00:00Z",
                    "completed_at": "2026-08-10T12:00:05Z",
                    "files": [
                        {
                            "source_key": "interpay",
                            "original_filename": "Interpay_10.08.2026.xlsx",
                            "business_date": "2026-08-10",
                        }
                    ],
                }
            ]
        }
    }
