"""AR (AirtelTigo cash-in) export parser.

Join key: EXT_TXN_NUMBER — matched against Interpay Ref Number, NOT System
Trans ID (the one counterparty that keys off the ref). Status: transfer_Status
(TS = success, TF = failed). No per-transaction amount cross-check.

Amount column is "approved_value" (col C — the template's E34 SUMIFS reads
AR!C:C, filtered on service_type="cashin" and transfer_Status="TS").

Dates arrive as native Excel datetimes (no string parsing normally needed).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import parse_counterparty, parse_datetime
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

STATUS_HEADER = "transfer_Status"
SERVICE_TYPE_HEADER = "service_type"
AMOUNT_HEADER = "approved_value"

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.AR_AIRTELTIGO,
        key_header=JOIN_SPECS[SourceKey.AR_AIRTELTIGO].counterparty_key_header,
        status_header=STATUS_HEADER,
        amount_header=AMOUNT_HEADER,
        header_probes=frozenset({SERVICE_TYPE_HEADER}),
    )
