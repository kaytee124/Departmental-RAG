"""Merchant & OVA time-window filter (midnight→as_of vs full day)."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from app.revenue_assurance.schemas import CounterpartyRow, InterpayRow, SourceKey
from app.revenue_assurance.time_window import (
    event_time,
    filter_rows,
    in_window,
    missing_timestamp_warning,
    status_update_bounds,
    summary_bounds,
)

RUN_DATE = date(2026, 8, 10)
AS_OF = datetime(2026, 8, 10, 6, 0, 0)


def _ip(txn_date: str | None, *, row_number: int = 2) -> InterpayRow:
    return InterpayRow(
        row_number=row_number,
        system_trans_id="1",
        ref_number="R1",
        status="success",
        status_raw="SUCCESS",
        net_to_customer=Decimal("10"),
        ova_name="UFSL",
        raw={"Transaction Date": txn_date, "OVA Name": "UFSL", "Amount Fcy": "10"},
    )


def _push(txn_date: str | None, *, row_number: int = 2) -> CounterpartyRow:
    return CounterpartyRow(
        source=SourceKey.INTERPUSH,
        row_number=row_number,
        key="1",
        status="success",
        status_raw="Successful",
        amount=Decimal("-10"),
        raw={"Date": txn_date},
    )


def test_summary_keeps_from_midnight_through_as_of() -> None:
    start, end = summary_bounds(RUN_DATE, AS_OF)
    assert start == datetime(2026, 8, 10, 0, 0, 0)
    assert end == AS_OF

    midnight = _ip("10/08/2026 12:00:00AM", row_number=2)
    before_as_of = _ip("10/08/2026 05:59:59AM", row_number=3)
    at_as_of = _ip("10/08/2026 06:00:00AM", row_number=4)
    after_as_of = _ip("10/08/2026 06:00:01AM", row_number=5)
    previous_night = _ip("09/08/2026 11:59:59PM", row_number=6)

    kept, missing = filter_rows(
        SourceKey.INTERPAY,
        [
            midnight,
            before_as_of,
            at_as_of,
            after_as_of,
            previous_night,
        ],
        start,
        end,
    )
    assert missing == 0
    assert [row.row_number for row in kept] == [2, 3, 4]


def test_status_update_keeps_full_business_day() -> None:
    start, end = status_update_bounds(RUN_DATE)
    assert start == datetime(2026, 8, 10, 0, 0, 0)
    assert end.hour == 23 and end.minute == 59

    early = _ip("10/08/2026 12:00:00AM")
    late = _ip("10/08/2026 11:59:47PM", row_number=3)
    next_morning = _ip("11/08/2026 12:00:01AM", row_number=4)
    kept, missing = filter_rows(SourceKey.INTERPAY, [early, late, next_morning], start, end)
    assert missing == 0
    assert [row.row_number for row in kept] == [2, 3]


def test_missing_timestamp_is_excluded_and_warned() -> None:
    start, end = summary_bounds(RUN_DATE, AS_OF)
    blank = _ip(None)
    empty = _ip("")
    good = _ip("10/08/2026 01:00:00AM", row_number=4)
    kept, missing = filter_rows(SourceKey.INTERPAY, [blank, empty, good], start, end)
    assert missing == 2
    assert [row.row_number for row in kept] == [4]
    assert "missing timestamp" in (missing_timestamp_warning(SourceKey.INTERPAY, missing) or "")
    assert missing_timestamp_warning(SourceKey.INTERPAY, 0) is None


def test_counterparty_date_column_and_naive_compare() -> None:
    start, end = summary_bounds(RUN_DATE, AS_OF)
    in_range = _push("10/08/2026 05:00:00")
    too_late = _push("10/08/2026 09:00:00", row_number=3)
    kept, missing = filter_rows(SourceKey.INTERPUSH, [in_range, too_late], start, end)
    assert missing == 0
    assert [row.row_number for row in kept] == [2]
    ts = event_time(SourceKey.INTERPUSH, in_range)
    assert ts is not None
    assert in_window(ts, start, end)
    assert ts.tzinfo is None
