"""EP Voda-cashout export parser.

Join key: Reference when the column exists (10.08 layout). Telecel account
statements have no Reference column — the System Trans ID is embedded in
Details as ``Ref:    209246660``. Status: Transaction Status (e.g.
"Completed"). Amount: Withdrawn — negative in the export, checked against
Interpay Net To Customer with the sum-to-zero rule. Paid In rows (empty
Withdrawn) are discarded as not part of cashout recon. Reason Type drives
the internal-transfer exclusion ("funds transfer").

Date format: 10/08/2026 23:50:01 (DD/MM/YYYY, 24-hour).
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import (
    get_value,
    parse_counterparty,
    parse_datetime,
    to_key,
    to_text,
)
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

STATUS_HEADER = "Transaction Status"
AMOUNT_HEADER = "Withdrawn"
REASON_HEADER = "Reason Type"
DETAILS_HEADER = "Details"
HEADER_PROBES = frozenset({AMOUNT_HEADER})

_DATE_FORMATS = ("%d/%m/%Y %H:%M:%S",)
_REF_IN_DETAILS = re.compile(r"Ref:\s*(\d+)", re.IGNORECASE)


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def derive_key(raw: dict[str, Any]) -> str | None:
    """Reference column first; else the ``Ref:`` token inside Details."""
    key = to_key(get_value(raw, JOIN_SPECS[SourceKey.EP_VODA].counterparty_key_header))
    if key is not None:
        return key
    details = to_text(get_value(raw, DETAILS_HEADER))
    if details is None:
        return None
    matched = _REF_IN_DETAILS.search(details)
    if matched is None:
        return None
    return to_key(matched.group(1))


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.EP_VODA,
        key_header=JOIN_SPECS[SourceKey.EP_VODA].counterparty_key_header,
        status_header=STATUS_HEADER,
        amount_header=AMOUNT_HEADER,
        key_fn=derive_key,
        header_probes=HEADER_PROBES,
    )
