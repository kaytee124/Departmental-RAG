"""EP Remit export parser.

Join key header is literally "ternal id" (misspelled in the source export) —
reproduced as-is; the real sheet carries BOTH "External id" and "ternal id".
Status + Amount are cross-checked (amounts are negative; sum-to-zero rule).
Type distinguishes Transfer rows for the Reconciliation line items.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import parse_counterparty, parse_datetime
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

STATUS_HEADER = "Status"
AMOUNT_HEADER = "Amount"
TYPE_HEADER = "Type"
PROVIDER_CATEGORY_HEADER = "Provider category"

# EP Remit had zero data rows on the inspected day — date format unconfirmed.
_DATE_FORMATS = (
    "%d/%m/%Y %I:%M:%S%p",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
)


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.EP_REMIT,
        key_header=JOIN_SPECS[SourceKey.EP_REMIT].counterparty_key_header,
        status_header=STATUS_HEADER,
        amount_header=AMOUNT_HEADER,
    )
