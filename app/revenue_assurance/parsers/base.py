"""Shared reading/normalization helpers for source export parsers.

Reads .xlsx / .xlsm (first sheet, computed values), legacy .xls (via xlrd),
and .csv. Header lookup is case-insensitive and whitespace-tolerant; join
keys collapse Excel float artifacts (123.0 -> "123") and leading-zero padding
(000209246812 -> "209246812") so cross-file joins do not silently miss.

Blank-header columns are KEPT under synthetic ``_col_{n}`` keys (1-based
column position): the real Interpush export carries its join key in an
unnamed column C, so dropping headerless columns would break the join.

Repeated header names are also KEPT as distinct keys (``__dup_col_{n}``
suffix): the real Interpush export carries a dozen "Currency" columns, and
collapsing them would shift every later column — breaking the template-exact
column letters the live report formulas depend on. ``display_header`` renders
both back the way the source sheet showed them.

Some exports ship a preamble (Interpay title/date rows, Vodafone account
statement metadata). Parsers pass ``header_probes`` so the reader scans the
first few rows for the real header instead of treating the title as columns.
"""

from __future__ import annotations

import csv
from collections.abc import Callable, Iterator
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from app.revenue_assurance.matching.status_rules import normalize_status
from app.revenue_assurance.schemas import CounterpartyRow, SourceKey

SYNTHETIC_HEADER_PREFIX = "_col_"
DUPLICATE_HEADER_MARKER = "__dup_col_"
HEADER_PROBE_SCAN_ROWS = 15

# One probe set, or several alternatives (an export that changed its header
# names between releases): the first scanned row satisfying ANY set wins.
HeaderProbes = frozenset[str] | tuple[frozenset[str], ...]


def synthetic_header(position: int) -> str:
    """Key used for a blank-header column at 1-based ``position``."""
    return f"{SYNTHETIC_HEADER_PREFIX}{position}"


def is_synthetic_header(header: str) -> bool:
    return header.startswith(SYNTHETIC_HEADER_PREFIX)


def duplicate_header(text: str, position: int) -> str:
    """Key used for a repeated header name at 1-based ``position``."""
    return f"{text}{DUPLICATE_HEADER_MARKER}{position}"


def display_header(header: str) -> str | None:
    """Header as the source sheet showed it: None for synthetic blank-column
    keys, the original text for deduplicated repeats."""
    if is_synthetic_header(header):
        return None
    marker = header.rfind(DUPLICATE_HEADER_MARKER)
    if marker != -1:
        return header[:marker]
    return header


def _normalize_headers(header_row: tuple[Any, ...] | list[Any]) -> list[str]:
    headers: list[str] = []
    seen: set[str] = set()
    for position, cell in enumerate(header_row, start=1):
        text = str(cell).strip() if cell is not None else ""
        name = text if text else synthetic_header(position)
        if name in seen:
            name = duplicate_header(text, position)
        seen.add(name)
        headers.append(name)
    return headers


def _cell_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _is_empty_row(values: tuple[Any, ...] | list[Any] | None) -> bool:
    if values is None:
        return True
    return all(v is None or (isinstance(v, str) and not v.strip()) for v in values)


def _probe_sets(probes: HeaderProbes | None) -> list[set[str]]:
    if not probes:
        return []
    alternatives = probes if isinstance(probes, tuple) else (probes,)
    wanted: list[set[str]] = []
    for alternative in alternatives:
        names = {probe.strip().lower() for probe in alternative if probe.strip()}
        if names:
            wanted.append(names)
    return wanted


def _find_header_index(rows: list[tuple[Any, ...] | list[Any]], probes: HeaderProbes | None) -> int:
    wanted = _probe_sets(probes)
    if not wanted:
        return 0
    for idx, row in enumerate(rows):
        cells = {_cell_text(cell).lower() for cell in row if _cell_text(cell)}
        if any(names <= cells for names in wanted):
            return idx
    return 0


def _dict_row(headers: list[str], values: tuple[Any, ...] | list[Any]) -> dict[str, Any]:
    return {
        header: (values[idx] if idx < len(values) else None) for idx, header in enumerate(headers)
    }


def _rows_from_iterator(
    iterator: Iterator[tuple[Any, ...] | list[Any]],
    header_probes: HeaderProbes | None,
) -> list[dict[str, Any]]:
    buffer: list[tuple[Any, ...] | list[Any]] = []
    for idx, row in enumerate(iterator):
        buffer.append(row)
        if idx + 1 >= HEADER_PROBE_SCAN_ROWS:
            break
    if not buffer:
        return []
    header_idx = _find_header_index(buffer, header_probes)
    headers = _normalize_headers(buffer[header_idx])
    records: list[dict[str, Any]] = []
    for values in buffer[header_idx + 1 :]:
        if _is_empty_row(values):
            continue
        records.append(_dict_row(headers, values))
    for values in iterator:
        if _is_empty_row(values):
            continue
        records.append(_dict_row(headers, values))
    return records


def read_rows(path: Path, *, header_probes: HeaderProbes | None = None) -> list[dict[str, Any]]:
    """Read the first sheet (xlsx/xls) or a csv file into raw row dicts keyed by header."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        return _read_csv(path, header_probes)
    if suffix == ".xls":
        return _read_xls(path, header_probes)
    return _read_xlsx(path, header_probes)


def _read_csv(path: Path, header_probes: HeaderProbes | None) -> list[dict[str, Any]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return _rows_from_iterator(csv.reader(fh), header_probes)


def _read_xlsx(path: Path, header_probes: HeaderProbes | None) -> list[dict[str, Any]]:
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        # Some counterparty exports (GHIPSS, TCS) ship a stale dimension
        # cache of max_row=1; reset so iter_rows actually yields the data.
        if hasattr(sheet, "reset_dimensions"):
            sheet.reset_dimensions()
        return _rows_from_iterator(sheet.iter_rows(values_only=True), header_probes)
    finally:
        workbook.close()


def _xlrd_cell_value(cell: Any, datemode: int) -> Any:
    import xlrd

    if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return None
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            return xlrd.xldate_as_datetime(cell.value, datemode)
        except (ValueError, OverflowError):
            return cell.value
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(cell.value)
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        value = cell.value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        return value
    text = str(cell.value).strip() if cell.value is not None else ""
    return text or None


def _read_xls(path: Path, header_probes: HeaderProbes | None) -> list[dict[str, Any]]:
    import xlrd

    book = xlrd.open_workbook(path)
    sheet = book.sheet_by_index(0)

    def iter_rows() -> Iterator[tuple[Any, ...]]:
        for row_idx in range(sheet.nrows):
            yield tuple(
                _xlrd_cell_value(sheet.cell(row_idx, col_idx), book.datemode)
                for col_idx in range(sheet.ncols)
            )

    return _rows_from_iterator(iter_rows(), header_probes)


def get_value(row: dict[str, Any], header: str) -> Any:
    """Case-insensitive, whitespace-tolerant header lookup."""
    if header in row:
        return row[header]
    wanted = header.strip().lower()
    for key, value in row.items():
        if key.strip().lower() == wanted:
            return value
    return None


def first_value(row: dict[str, Any], headers: str | tuple[str, ...]) -> Any:
    """``get_value`` over header aliases: the first alias with a non-empty cell wins.

    Counterparty exports rename columns between releases (GHIPSS shipped
    "Transaction Amount" in August and "Amount" in November), so parsers list
    every name they have seen rather than hard-coding one.
    """
    if isinstance(headers, str):
        return get_value(row, headers)
    for header in headers:
        value = get_value(row, header)
        if value not in (None, ""):
            return value
    return None


def to_key(value: Any) -> str | None:
    """Normalize a join-key cell for exact matching across files.

    Strips leading zeros from all-digit keys so GHIPSS/TCS text
    ``000209246812`` matches Interpay's integer ``209246812``.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return str(int(text))
    return text


def to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, int | float):
        return Decimal(str(value))
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        return None


def to_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def parse_datetime(value: Any, formats: tuple[str, ...]) -> datetime | None:
    """Parse a date cell; native Excel datetimes pass through, else try each format."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text = str(value).strip()
    if not text:
        return None
    for fmt in formats:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def parse_counterparty(
    path: Path,
    *,
    source: SourceKey,
    key_header: str,
    status_header: str | tuple[str, ...] | None,
    amount_header: str | tuple[str, ...] | None,
    key_fn: Callable[[dict[str, Any]], str | None] | None = None,
    header_probes: HeaderProbes | None = None,
) -> list[CounterpartyRow]:
    """Generic counterparty export -> normalized rows (internal rules applied later).

    ``key_fn`` overrides the simple ``key_header`` lookup for sources whose join
    key needs derivation (e.g. Interpush's unnamed column / ``br``-prefixed id).
    ``status_header`` / ``amount_header`` may list aliases (first non-empty wins,
    see ``first_value``). ``header_probes`` skips preamble rows until a row
    containing every header of one probe set is found.
    """
    records: list[CounterpartyRow] = []
    probes = header_probes if header_probes is not None else frozenset({key_header})
    for idx, raw in enumerate(read_rows(path, header_probes=probes), start=2):
        status_raw = first_value(raw, status_header) if status_header else None
        key = key_fn(raw) if key_fn is not None else to_key(get_value(raw, key_header))
        records.append(
            CounterpartyRow(
                source=source,
                row_number=idx,
                key=key,
                status=normalize_status(source, status_raw) if status_header else None,
                status_raw=to_text(status_raw),
                amount=to_decimal(first_value(raw, amount_header)) if amount_header else None,
                raw=raw,
            )
        )
    return records
