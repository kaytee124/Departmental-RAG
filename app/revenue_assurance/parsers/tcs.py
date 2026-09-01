"""TCS export parser.

Join key: Reference Number. Status comes from the numeric Final Action Code
(100 / 999 = failed, see status_rules). No per-transaction amount cross-check.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import parse_counterparty, parse_datetime
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

STATUS_HEADER = "Final Action Code"
AMOUNT_HEADER = "Amount"

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.TCS,
        key_header=JOIN_SPECS[SourceKey.TCS].counterparty_key_header,
        status_header=STATUS_HEADER,
        amount_header=AMOUNT_HEADER,
        header_probes=frozenset({STATUS_HEADER}),
    )
