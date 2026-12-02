"""Business-date sanity check for staged exports.

Each counterparty export carries its own transaction timestamps. When an
analyst stages the wrong day's file (e.g. a GHIPSS export pulled on the 13th
that only holds the 13th's traffic under a 12.11 folder) every lookup into
Interpay misses, the source's recon lines collapse to zero and the workbook
shows a column of #N/A. Nothing in the engine is wrong, so instead of failing
the run this module produces human-readable warnings that are persisted on
``run.totals["warnings"]`` and surfaced in the portal.

Multi-day exports are normal (GHIPSS/TCS/Interpush often cover a weekend); a
file is only flagged when the run date lies entirely outside the span of
dates it contains.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime
from typing import Any

from app.revenue_assurance.parsers import (
    ar_airteltigo,
    ep_remit,
    ep_voda,
    ghipss,
    interpay,
    interpush,
    tcs,
)
from app.revenue_assurance.parsers.base import first_value
from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey

SOURCE_LABELS: dict[SourceKey, str] = {
    SourceKey.INTERPAY: "Interpay",
    SourceKey.INTERPUSH: "Interpush",
    SourceKey.EP_REMIT: "EP Remit",
    SourceKey.GHIPSS: "GHIPSS",
    SourceKey.TCS: "TCS",
    SourceKey.AR_AIRTELTIGO: "AirtelTigo",
    SourceKey.EP_VODA: "EP Voda",
}

# (raw header aliases, parser) per source. First non-empty header wins.
DATE_COLUMNS: dict[SourceKey, tuple[tuple[str, ...], Callable[[Any], datetime | None]]] = {
    SourceKey.INTERPAY: ((interpay.DATE_HEADER,), interpay.parse_export_date),
    SourceKey.INTERPUSH: (("Date",), interpush.parse_export_date),
    SourceKey.EP_REMIT: (("Date",), ep_remit.parse_export_date),
    SourceKey.GHIPSS: (("Transaction Date", "Business Date"), ghipss.parse_export_date),
    SourceKey.TCS: (("Date/Time",), tcs.parse_export_date),
    SourceKey.AR_AIRTELTIGO: (
        ("TRANSFER_DATE", "Transaction Date & Time"),
        ar_airteltigo.parse_export_date,
    ),
    SourceKey.EP_VODA: (("Completion Time", "Initiation Time"), ep_voda.parse_export_date),
}


def date_range(
    source: SourceKey, rows: list[CounterpartyRow] | list[InterpayRow]
) -> tuple[date, date] | None:
    """Earliest and latest transaction date in the export, or None if unparseable."""
    spec = DATE_COLUMNS.get(source)
    if spec is None or not rows:
        return None
    headers, parser = spec
    earliest: date | None = None
    latest: date | None = None
    for row in rows:
        parsed = parser(first_value(row.raw, headers))
        if parsed is None:
            continue
        day = parsed.date()
        if earliest is None or day < earliest:
            earliest = day
        if latest is None or day > latest:
            latest = day
    if earliest is None or latest is None:
        return None
    return earliest, latest


def coverage_warning(
    source: SourceKey,
    rows: list[CounterpartyRow] | list[InterpayRow],
    run_date: date,
) -> str | None:
    """Warning text when ``run_date`` is outside the dates the export covers."""
    span = date_range(source, rows)
    if span is None:
        return None
    earliest, latest = span
    if earliest <= run_date <= latest:
        return None
    label = SOURCE_LABELS.get(source, source.value)
    covered = (
        f"{earliest:%d.%m.%Y} only"
        if earliest == latest
        else f"{earliest:%d.%m.%Y} to {latest:%d.%m.%Y}"
    )
    return (
        f"{label} file covers {covered}, but this run is for {run_date:%d.%m.%Y}. "
        f"Its transactions will not match Interpay; stage the {run_date:%d.%m.%Y} export "
        "and run again."
    )


def coverage_warnings(
    run_date: date,
    interpay_rows: list[InterpayRow],
    counterparty_rows: dict[SourceKey, list[CounterpartyRow]],
) -> list[str]:
    warnings: list[str] = []
    text = coverage_warning(SourceKey.INTERPAY, interpay_rows, run_date)
    if text:
        warnings.append(text)
    for source, rows in counterparty_rows.items():
        text = coverage_warning(source, rows, run_date)
        if text:
            warnings.append(text)
    return warnings
