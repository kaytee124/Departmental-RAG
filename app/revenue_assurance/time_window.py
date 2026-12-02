"""Txn timestamps for Merchant & OVA summary / status-update workbooks.

Summary keeps rows with ``run_date 00:00:00 <= ts <= as_of`` (cumulative from
midnight, not a rolling slice). Status update keeps the full business day
``run_date 00:00:00 <= ts <= run_date 23:59:59.999999``.

Timestamps are naive local, matching the parsers (Africa/Accra / export-local).
Rows with no parseable timestamp are excluded — never treated as in-window —
and counted so the builder can emit a coverage warning.
"""

from __future__ import annotations

from datetime import date, datetime, time

from app.revenue_assurance.date_coverage import DATE_COLUMNS, SOURCE_LABELS
from app.revenue_assurance.parsers.base import first_value
from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey

# Inclusive end of the business day (datetime.max.time() is 23:59:59.999999).
_DAY_END = time.max


def event_time(source: SourceKey, row: InterpayRow | CounterpartyRow) -> datetime | None:
    """Parse the source's transaction datetime, or None if missing/unparseable."""
    spec = DATE_COLUMNS.get(source)
    if spec is None:
        return None
    headers, parser = spec
    parsed = parser(first_value(row.raw, headers))
    if parsed is None:
        return None
    if parsed.tzinfo is not None:
        return parsed.replace(tzinfo=None)
    return parsed


def summary_bounds(run_date: date, as_of: datetime) -> tuple[datetime, datetime]:
    """Midnight of ``run_date`` through ``as_of`` (naive local)."""
    start = datetime.combine(run_date, time.min)
    end = as_of.replace(tzinfo=None) if as_of.tzinfo is not None else as_of
    return start, end


def status_update_bounds(run_date: date) -> tuple[datetime, datetime]:
    """Midnight through end of ``run_date``."""
    return datetime.combine(run_date, time.min), datetime.combine(run_date, _DAY_END)


def in_window(ts: datetime, start: datetime, end: datetime) -> bool:
    if ts.tzinfo is not None:
        ts = ts.replace(tzinfo=None)
    return start <= ts <= end


def filter_rows[RowT: InterpayRow | CounterpartyRow](
    source: SourceKey,
    rows: list[RowT],
    start: datetime,
    end: datetime,
) -> tuple[list[RowT], int]:
    """Keep rows whose event time sits in ``[start, end]``.

    Returns ``(kept, missing_timestamp_count)``. Missing timestamps are dropped
    and counted; they are not treated as in-window.
    """
    kept: list[RowT] = []
    missing = 0
    for row in rows:
        ts = event_time(source, row)
        if ts is None:
            missing += 1
            continue
        if in_window(ts, start, end):
            kept.append(row)
    return kept, missing


def missing_timestamp_warning(source: SourceKey, missing: int) -> str | None:
    if missing <= 0:
        return None
    label = SOURCE_LABELS.get(source, source.value)
    noun = "row" if missing == 1 else "rows"
    return f"{label}: {missing} {noun} excluded from Merchant & OVA reports (missing timestamp)"
