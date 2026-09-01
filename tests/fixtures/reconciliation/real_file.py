"""Split the real CASHOUT RECON workbook into per-source *raw* export files.

The combined workbook's source sheets carry workbook-derived check columns
(XLOOKUP results such as Interpush's INTERPAY / amt in IP / DIF or Interpay's
seven check columns). The splitter strips those so the engine must recompute
everything from raw data — that's the whole point of the golden test.

Stripping is by header name (case/space-insensitive) plus explicit 1-based
column positions for derived columns that have no header at all (the AR
status-lookup column, EP Voda's blank-headed amt/DIF pair, Interpush's empty
spill column 55). Unnamed RAW columns — Interpush's key column C, Interpay's
phone column U — are kept.

Output filenames use the real dot-date form (``interpay_10.08.2026.xlsx``) so
the run also exercises the DD.MM.YYYY filename date extraction.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook

REAL_WORKBOOK = Path(__file__).parent / "CASHOUT RECON 10.08.2026.xlsx"
REAL_BUSINESS_DATE_TOKEN = "10.08.2026"

# source key -> (sheet name, output filename, derived header names, derived col positions)
_SHEET_SPECS: dict[str, tuple[str, str, frozenset[str], frozenset[int]]] = {
    "interpay": (
        "Interpay",
        f"interpay_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset({"check 2-interpush", "interpush", "ep remit", "ep voda", "ghipss", "tcs", "ar"}),
        frozenset(),
    ),
    "interpush": (
        "Interpush",
        f"interpush_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset({"interpay", "amt in ip", "dif"}),
        frozenset({55}),
    ),
    "ep_remit": (
        "EP Remit",
        f"ep_remit_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset(),
        frozenset({52, 53, 54}),  # headers are 'IP', 'IP', 'diff'
    ),
    "ghipss": (
        "GHIPSS",
        f"ghipss_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset({"status in ip"}),
        frozenset(),
    ),
    "tcs": (
        "TCS",
        f"tcs_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        # "Check Status" (col J) is kept as raw so the report's own status-in-IP
        # check column lands at K, exactly where the template's formulas expect.
        frozenset({"status in ip", "remarks"}),
        frozenset(),
    ),
    "ar_airteltigo": (
        "AR",
        f"ar_export_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset(),
        frozenset({16}),  # unnamed status-lookup column
    ),
    "ep_voda": (
        "EP Voda- cashout ",
        f"epvoda_{REAL_BUSINESS_DATE_TOKEN}.xlsx",
        frozenset({"check 2"}),
        frozenset({14, 15}),  # ' ' amt-in-IP column and the unnamed DIF column
    ),
}


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def split_real_workbook(
    out_dir: Path,
    *,
    only: set[str] | None = None,
    workbook_path: Path = REAL_WORKBOOK,
) -> dict[str, Path]:
    """Write raw per-source export files derived from the combined workbook."""
    out_dir.mkdir(parents=True, exist_ok=True)
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    written: dict[str, Path] = {}
    try:
        for source_key, (sheet_name, filename, drop_names, drop_positions) in _SHEET_SPECS.items():
            if only is not None and source_key not in only:
                continue
            sheet = workbook[sheet_name]
            rows_iter = sheet.iter_rows(values_only=True)
            header_row = next(rows_iter)
            keep = [
                index
                for index, header in enumerate(header_row)
                if (index + 1) not in drop_positions
                and (header is None or str(header).strip().lower() not in drop_names)
            ]

            out_workbook = Workbook()
            out_sheet = out_workbook.active
            out_sheet.append([header_row[index] for index in keep])
            for values in rows_iter:
                kept = [values[index] if index < len(values) else None for index in keep]
                if all(_is_empty(value) for value in kept):
                    continue  # formatted-but-empty tail rows, derived-only leftovers
                out_sheet.append(kept)

            path = out_dir / filename
            out_workbook.save(path)
            written[source_key] = path
    finally:
        workbook.close()
    return written
