"""GHIPSS export parser (covers MTN, AirtelTigo/Telecel cashouts routed via GHIPSS).

Join key: Reference. GHIPSS has NO independent status of its own — presence-only
matching; status/amount are never cross-checked (see JOIN_SPECS). The amount
column is "Transaction Amount" (verified against the real export; the template's
SUMIFS reads GHIPSS!F:F) and feeds the Reconciliation line items only.

Date format: 2026-08-10 23:59:53.0 (ISO-ish with a trailing fractional second).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import parse_counterparty, parse_datetime
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

INSTITUTION_HEADER = "Institution Name"
# The Interpay sheet's GHIPSS check column shows this value (the template's
# XLOOKUP returns GHIPSS!B:B), not a status — GHIPSS has none of its own.
INSTITUTION_CODE_HEADER = "Institution Code"
AMOUNT_HEADER = "Transaction Amount"

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.GHIPSS,
        key_header=JOIN_SPECS[SourceKey.GHIPSS].counterparty_key_header,
        status_header=None,
        amount_header=AMOUNT_HEADER,
        header_probes=frozenset({AMOUNT_HEADER}),
    )
