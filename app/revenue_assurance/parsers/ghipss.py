"""GHIPSS export parser (covers MTN, AirtelTigo/Telecel cashouts routed via GHIPSS).

Join key: Reference. GHIPSS has NO independent status of its own — presence-only
matching; status/amount are never cross-checked (see JOIN_SPECS). The amount
feeds the Reconciliation line items only.

The export's column names drift between releases, so every header below lists
the aliases seen so far (first non-empty wins):

* 17.08.2026: Reference, Institution Code, Institution Name, Src Account Number,
  Dest Account Number, Transaction Amount, Transaction Date, Business Date
* 06.11.2026: Reference, FI Code, FI Name, Txn Type, Src Account Number,
  Dest Account Number, Action Code, Action Code Desc, Amount, Transaction Date

The template workbook keeps the August names (the Reconciliation SUMIFS reads
GHIPSS!F:F = "Transaction Amount"); the report builder maps aliases onto them.

Date format: 2026-08-10 23:59:53.0 (ISO-ish with a trailing fractional second).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import parse_counterparty, parse_datetime
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

KEY_HEADER = JOIN_SPECS[SourceKey.GHIPSS].counterparty_key_header  # "Reference"

INSTITUTION_HEADER = "Institution Name"
INSTITUTION_HEADERS: tuple[str, ...] = (INSTITUTION_HEADER, "FI Name")
# The Interpay sheet's GHIPSS check column shows this value (the template's
# XLOOKUP returns GHIPSS!B:B), not a status — GHIPSS has none of its own.
INSTITUTION_CODE_HEADER = "Institution Code"
INSTITUTION_CODE_HEADERS: tuple[str, ...] = (INSTITUTION_CODE_HEADER, "FI Code")
AMOUNT_HEADER = "Transaction Amount"
AMOUNT_HEADERS: tuple[str, ...] = (AMOUNT_HEADER, "Amount")

# Template header -> aliases accepted from the raw export.
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    INSTITUTION_HEADER: INSTITUTION_HEADERS,
    INSTITUTION_CODE_HEADER: INSTITUTION_CODE_HEADERS,
    AMOUNT_HEADER: AMOUNT_HEADERS,
}

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.GHIPSS,
        key_header=KEY_HEADER,
        status_header=None,
        amount_header=AMOUNT_HEADERS,
        # Probe on the join key only: the amount column is named differently per release.
        header_probes=frozenset({KEY_HEADER}),
    )
