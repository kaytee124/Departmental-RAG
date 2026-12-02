"""AR (AirtelTigo cash-in) export parser.

Join key: EXT_TXN_NUMBER — matched against Interpay Ref Number, NOT System
Trans ID (the one counterparty that keys off the ref). Status: transfer_Status
(TS = success, TF = failed). No per-transaction amount cross-check.

Two export shapes have been seen; the template workbook (and the
Reconciliation E34 SUMIFS reading ``AR!C:C`` / ``AR!D:D`` / ``AR!K:K``) keeps
the first one's names, so the report builder maps aliases onto them:

* 17.08.2026 (account statement): account_id, TRANSFER_DATE, approved_value,
  service_type (CASHIN / MERCHPAY / ROLLBACK), ..., transfer_Status,
  reference_number, EXT_TXN_NUMBER, ...
* 30.10.2026 / 02.11.2026 (CHANNEL_DOMAIN_TRANSACTION_REPORT): five preamble
  rows (title, selection criteria, From/To Date) then Record No, Transaction Id,
  Reference Number, Transaction Date & Time, Source Name, Source Mobile Number,
  Destination Name, Destination Mobile Number, Destination Category,
  Transaction Type (Cash in / Merchant Payment / RollBack), Transaction Status,
  Transaction Amount (GHC.), E-levy Charge, balances...

``service_type()`` collapses both spellings of the type into the tokens the
template formulas filter on (``cashin`` / ``merchpay`` / ``rollback``).

Dates arrive as native Excel datetimes or ``YYYY-MM-DD HH:MM:SS`` text.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from app.revenue_assurance.matching.join_keys import JOIN_SPECS
from app.revenue_assurance.parsers.base import (
    first_value,
    parse_counterparty,
    parse_datetime,
    to_key,
    to_text,
)
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

KEY_HEADER = JOIN_SPECS[SourceKey.AR_AIRTELTIGO].counterparty_key_header  # "EXT_TXN_NUMBER"
KEY_HEADERS: tuple[str, ...] = (KEY_HEADER, "Reference Number")
STATUS_HEADER = "transfer_Status"
STATUS_HEADERS: tuple[str, ...] = (STATUS_HEADER, "Transaction Status")
SERVICE_TYPE_HEADER = "service_type"
SERVICE_TYPE_HEADERS: tuple[str, ...] = (SERVICE_TYPE_HEADER, "Transaction Type")
AMOUNT_HEADER = "approved_value"
AMOUNT_HEADERS: tuple[str, ...] = (AMOUNT_HEADER, "Transaction Amount (GHC.)")

# Template header -> aliases accepted from the raw export (first non-empty wins).
HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "account_id": ("account_id", "Source Mobile Number"),
    "TRANSFER_DATE": ("TRANSFER_DATE", "Transaction Date & Time"),
    AMOUNT_HEADER: AMOUNT_HEADERS,
    SERVICE_TYPE_HEADER: SERVICE_TYPE_HEADERS,
    "SECOND_PARTY_ACCOUNT_ID": ("SECOND_PARTY_ACCOUNT_ID", "Destination Mobile Number"),
    STATUS_HEADER: STATUS_HEADERS,
    "reference_number": ("reference_number", "Transaction Id"),
    KEY_HEADER: KEY_HEADERS,
    "ATTR_1_NAME": ("ATTR_1_NAME", "Destination Name"),
}

# Either export shape identifies the header row.
HEADER_PROBES: tuple[frozenset[str], ...] = (
    frozenset({SERVICE_TYPE_HEADER}),
    frozenset({"Transaction Type", "Transaction Status"}),
)

SERVICE_CASHIN = "cashin"
SERVICE_MERCHPAY = "merchpay"
SERVICE_ROLLBACK = "rollback"

_DATE_FORMATS = ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M:%S")


def parse_export_date(value: Any) -> datetime | None:
    return parse_datetime(value, _DATE_FORMATS)


def normalize_service_type(value: Any) -> str | None:
    """Collapse both export spellings onto the template tokens.

    ``CASHIN`` / ``Cash in`` -> ``cashin``; ``MERCHPAY`` / ``Merchant Payment``
    / ``Merchant Payment Single Step`` -> ``merchpay``; ``ROLLBACK`` /
    ``RollBack`` -> ``rollback``. Anything else is lower-cased with spaces
    removed so it still groups consistently.
    """
    text = to_text(value)
    if text is None:
        return None
    compact = "".join(text.lower().split())
    if compact.startswith("cashin"):
        return SERVICE_CASHIN
    if compact.startswith(("merchpay", "merchantpayment")):
        return SERVICE_MERCHPAY
    if compact.startswith("rollback"):
        return SERVICE_ROLLBACK
    return compact


def service_type(raw: dict[str, Any]) -> str | None:
    """Normalised service type for a raw AR row (either export shape)."""
    return normalize_service_type(first_value(raw, SERVICE_TYPE_HEADERS))


def _key(raw: dict[str, Any]) -> str | None:
    return to_key(first_value(raw, KEY_HEADERS))


def parse(path: Path) -> list[CounterpartyRow]:
    return parse_counterparty(
        path,
        source=SourceKey.AR_AIRTELTIGO,
        key_header=KEY_HEADER,
        key_fn=_key,
        status_header=STATUS_HEADERS,
        amount_header=AMOUNT_HEADERS,
        header_probes=HEADER_PROBES,
    )
