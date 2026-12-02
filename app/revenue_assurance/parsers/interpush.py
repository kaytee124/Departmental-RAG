"""Interpush export parser.

Join key (verified against the real workbook): the *unnamed column C* carries
the bare transaction id (e.g. 209486833) that matches Interpay System Trans ID
(298/300 rows; the join is System-Trans-ID-only, see join_keys). ``External
id`` is the same id with a letter prefix (``br209486833``), so the fallback
strips leading letters. The template's dead ``interpush`` check column joined
Interpay Ref Number instead and matched nothing; its working ``check
2-interpush`` column is the System Trans ID join we reproduce (both sides
normalized via to_key).

Status + Amount are cross-checked against Interpay (amounts are NEGATIVE in
this export; the engine uses the sum-to-zero rule). From name / To name feed
the internal-transfer rule; Type distinguishes Transfer/Adjustment/Reversal.
"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.parsers.base import (
    get_value,
    parse_counterparty,
    parse_datetime,
    synthetic_header,
    to_key,
    to_text,
)
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

STATUS_HEADER = "Status"
AMOUNT_HEADER = "Amount"
TYPE_HEADER = "Type"
EXTERNAL_ID_HEADER = "External id"
KEY_COLUMN_POSITION = 3  # unnamed column C in the real export

_LEADING_LETTERS = re.compile(r"^[A-Za-z]+")

# Interpush export date format not pinned by the brief — accept common shapes.
_DATE_FORMATS = (
    "%d/%m/%Y %I:%M:%S%p",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",  # 06.11 export: "05/11/2026 19:59" (no seconds)
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M:%S",
)


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def derive_key(raw: dict[str, Any]) -> str | None:
    """Unnamed column C first; else External id stripped of its letter prefix."""
    key = to_key(get_value(raw, synthetic_header(KEY_COLUMN_POSITION)))
    if key is not None:
        return key
    external_id = to_text(get_value(raw, EXTERNAL_ID_HEADER))
    if external_id is None:
        return None
    return to_key(_LEADING_LETTERS.sub("", external_id, count=1))


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.INTERPUSH,
        key_header=synthetic_header(KEY_COLUMN_POSITION),
        status_header=STATUS_HEADER,
        amount_header=AMOUNT_HEADER,
        key_fn=derive_key,
        header_probes=frozenset({AMOUNT_HEADER, EXTERNAL_ID_HEADER}),
    )
