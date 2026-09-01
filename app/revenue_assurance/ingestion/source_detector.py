"""Filename -> source detection and business-date extraction (brief §5, open Q 11.5).

Filename conventions are unconfirmed, so detection is driven by the
RECON_FILENAME_PATTERNS config (substring -> source key, case-insensitive,
longest pattern wins) — no fragile hardcoded fragments.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from pathlib import Path

from app.revenue_assurance.schemas import SourceKey

# .xls is the legacy binary format some counterparties still export
# (e.g. the Telecel/Vodafone account statement) — read via xlrd.
SUPPORTED_EXTENSIONS = {".xlsx", ".xlsm", ".xls", ".csv"}

_DATE_REGEXES: tuple[tuple[re.Pattern[str], tuple[str, str, str]], ...] = (
    (re.compile(r"(\d{4})-(\d{2})-(\d{2})"), ("y", "m", "d")),
    (re.compile(r"(\d{2})_(\d{2})_(\d{4})"), ("d", "m", "y")),
    (re.compile(r"(\d{2})-(\d{2})-(\d{4})"), ("d", "m", "y")),
    # Dot dates as in the real workbook name: "CASHOUT RECON 10.08.2026.xlsx"
    (re.compile(r"(\d{2})\.(\d{2})\.(\d{4})"), ("d", "m", "y")),
    # Compact dates as in raw exports: "GHIPPSS20260805.xlsx", "Vodafone_20260805.xls"
    (re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?!\d)"), ("y", "m", "d")),
)

# Interpay range exports name themselves month-first, US-style:
# "Interpay 08_05_2026_to_08_05_2026 (6).xlsx" is 5 Aug, not 8 May. The rule
# is keyed on the "_to_" range shape; single underscore dates stay day-first.
_RANGE_MDY_REGEX = re.compile(r"(\d{2})_(\d{2})_(\d{4})_to_\d{2}_\d{2}_\d{4}")


def detect_source(filename: str, pattern_map: dict[str, list[str]]) -> SourceKey | None:
    """Match configured substrings against the filename; longest pattern wins."""
    name = filename.lower()
    best: tuple[int, str] | None = None
    for source_key, patterns in pattern_map.items():
        for pattern in patterns:
            pattern_lower = pattern.strip().lower()
            found = pattern_lower and pattern_lower in name
            if found and (best is None or len(pattern_lower) > best[0]):
                best = (len(pattern_lower), source_key)
    if best is None:
        return None
    try:
        return SourceKey(best[1])
    except ValueError:
        return None


def extract_business_date(filename: str) -> date | None:
    """Pull a date out of the filename.

    Shapes: ISO, DD_MM_YYYY, DD-MM-YYYY, DD.MM.YYYY, YYYYMMDD, and Interpay
    ``MM_DD_YYYY_to_MM_DD_YYYY`` range names (month-first).
    """
    range_match = _RANGE_MDY_REGEX.search(filename)
    if range_match:
        month, day, year = range_match.groups()
        try:
            return date(int(year), int(month), int(day))
        except ValueError:
            pass
    for regex, order in _DATE_REGEXES:
        matched = regex.search(filename)
        if not matched:
            continue
        parts = dict(zip(order, matched.groups(), strict=True))
        try:
            return date(int(parts["y"]), int(parts["m"]), int(parts["d"]))
        except ValueError:
            continue
    return None


def is_supported_file(path: Path) -> bool:
    if path.name.startswith("~$"):  # Excel lock/temp files
        return False
    return path.suffix.lower() in SUPPORTED_EXTENSIONS


def scan_incoming(
    incoming_dir: Path, pattern_map: dict[str, list[str]]
) -> dict[date, dict[SourceKey, Path]]:
    """Stage the latest file (by mtime) per (business date, source).

    Date comes from the filename when present, else the file's modified date.
    """
    staged: dict[date, dict[SourceKey, tuple[float, Path]]] = {}
    if not incoming_dir.is_dir():
        return {}
    for path in sorted(incoming_dir.iterdir()):
        if not path.is_file() or not is_supported_file(path):
            continue
        source = detect_source(path.name, pattern_map)
        if source is None:
            continue
        mtime = path.stat().st_mtime
        business_date = extract_business_date(path.name)
        if business_date is None:
            business_date = datetime.fromtimestamp(mtime).date()
        per_date = staged.setdefault(business_date, {})
        existing = per_date.get(source)
        if existing is None or mtime > existing[0]:
            per_date[source] = (mtime, path)
    return {
        day: {source: path for source, (_, path) in sources.items()}
        for day, sources in staged.items()
    }
