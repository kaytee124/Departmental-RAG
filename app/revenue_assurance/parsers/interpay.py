"""Interpay master ledger parser.

Columns used: System Trans ID, Interpay Ref Number, Status, Net To Customer,
OVA Name, Is Paid, Transaction Date (real header — not "Date").
Date format: 25/02/2026 11:59:47PM (DD/MM/YYYY, 12-hour, AM/PM).
Data statuses observed: SUCCESS / FAILED; "CONFLICT AT GATEWAY" also appears
in the template's own filter criteria and feeds the Reconciliation line items.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.status_rules import normalize_generic
from app.revenue_assurance.parsers.base import (
    get_value,
    parse_datetime,
    read_rows,
    to_decimal,
    to_key,
    to_text,
)
from app.revenue_assurance.schemas import InterpayRow

TRANSACTION_ID_HEADER = "Transaction ID"
SYSTEM_TRANS_ID_HEADER = "System Trans ID"
REF_NUMBER_HEADER = "Interpay Ref Number"
STATUS_HEADER = "Status"
AMOUNT_HEADER = "Net To Customer"
OVA_NAME_HEADER = "OVA Name"
IS_PAID_HEADER = "Is Paid"  # values: "Paid" / "Un-Paid"
DATE_HEADER = "Transaction Date"

_DATE_FORMATS = ("%d/%m/%Y %I:%M:%S%p", "%d/%m/%Y %I:%M:%S %p")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


HEADER_PROBES = frozenset({SYSTEM_TRANS_ID_HEADER})


def parse(path: Path) -> list[InterpayRow]:
    records: list[InterpayRow] = []
    for idx, raw in enumerate(read_rows(path, header_probes=HEADER_PROBES), start=2):
        status_raw = get_value(raw, STATUS_HEADER)
        records.append(
            InterpayRow(
                row_number=idx,
                system_trans_id=to_key(get_value(raw, SYSTEM_TRANS_ID_HEADER)),
                ref_number=to_key(get_value(raw, REF_NUMBER_HEADER)),
                status=normalize_generic(status_raw),
                status_raw=to_text(status_raw),
                net_to_customer=to_decimal(get_value(raw, AMOUNT_HEADER)),
                ova_name=to_text(get_value(raw, OVA_NAME_HEADER)),
                raw=raw,
            )
        )
    return records
