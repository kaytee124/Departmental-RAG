"""Filename -> source detection and business-date extraction (brief §5, open Q 11.5).

Filename conventions are unconfirmed, so detection is driven by the
RECON_FILENAME_PATTERNS config (substring -> source key, case-insensitive,
longest pattern wins) — no fragile hardcoded fragments.
"""

from __future__ import annotations

import re
from collections import Counter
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
    # Dot dates as in the real workbook / batch-folder names: "CASHOUT RECON 10.08.2026.xlsx",
    # "06.11.2026", "6.11.2026" (single-digit day/month tolerated).
    (re.compile(r"(?<!\d)(\d{1,2})\.(\d{1,2})\.(\d{4})(?!\d)"), ("d", "m", "y")),
    # Compact dates as in raw exports: "GHIPPSS20260805.xlsx", "Vodafone_20260805.xls",
    # optionally followed by a 6-digit HHMMSS generation time: "Voda_20261105220321.xlsx".
    (re.compile(r"(?<!\d)(\d{4})(\d{2})(\d{2})(?:\d{6})?(?!\d)"), ("y", "m", "d")),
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


def extract_batch_date(
    folder_name: str, files: list[Path], pattern_map: dict[str, list[str]]
) -> date | None:
    """Business date of a batch folder: the folder's own name wins (``06.11.2026``),
    else the Interpay export's date (the business day of the transactions)."""
    folder_date = extract_business_date(folder_name)
    if folder_date is not None:
        return folder_date
    for path in sorted(files):
        if detect_source(path.name, pattern_map) is SourceKey.INTERPAY:
            file_date = extract_business_date(path.name)
            if file_date is not None:
                return file_date
    return None


_StagedByDate = dict[date, dict[SourceKey, tuple[float, Path]]]


def _is_batch_folder(path: Path) -> bool:
    return path.is_dir() and not path.name.startswith((".", "~", "_"))


def _stage(staged: _StagedByDate, day: date, source: SourceKey, path: Path, mtime: float) -> None:
    per_date = staged.setdefault(day, {})
    existing = per_date.get(source)
    if existing is None or mtime > existing[0]:
        per_date[source] = (mtime, path)


def _stage_batch_folder(
    folder: Path, pattern_map: dict[str, list[str]], staged: _StagedByDate
) -> None:
    """Every detected export in a batch folder shares one business date.

    Counterparty exports are timestamped at generation time (often after midnight),
    so per-file dates straddle days; the folder is the unit of truth instead.
    """
    files: list[tuple[SourceKey, Path, float]] = []
    for path in sorted(folder.iterdir()):
        if not path.is_file() or not is_supported_file(path):
            continue
        source = detect_source(path.name, pattern_map)
        if source is None:
            continue
        files.append((source, path, path.stat().st_mtime))
    if not files:
        return
    batch_date = extract_batch_date(folder.name, [path for _, path, _ in files], pattern_map)
    if batch_date is None:
        file_dates = Counter(
            d for d in (extract_business_date(path.name) for _, path, _ in files) if d is not None
        )
        if file_dates:
            batch_date = file_dates.most_common(1)[0][0]
        else:
            batch_date = datetime.fromtimestamp(max(mtime for _, _, mtime in files)).date()
    for source, path, mtime in files:
        _stage(staged, batch_date, source, path, mtime)


def scan_incoming(
    incoming_dir: Path, pattern_map: dict[str, list[str]]
) -> dict[date, dict[SourceKey, Path]]:
    """Stage the latest file (by mtime) per (business date, source).

    Two layouts are supported side by side:

    * ``incoming/<batch folder>/<exports>`` — one subfolder is one business date
      (see :func:`extract_batch_date`); all its files are staged under that date.
    * Loose files in ``incoming/`` — dated individually from the filename when
      present, else from the file's modified date.
    """
    staged: _StagedByDate = {}
    if not incoming_dir.is_dir():
        return {}
    for path in sorted(incoming_dir.iterdir()):
        if _is_batch_folder(path):
            _stage_batch_folder(path, pattern_map, staged)
            continue
        if not path.is_file() or not is_supported_file(path):
            continue
        source = detect_source(path.name, pattern_map)
        if source is None:
            continue
        mtime = path.stat().st_mtime
        business_date = extract_business_date(path.name)
        if business_date is None:
            business_date = datetime.fromtimestamp(mtime).date()
        _stage(staged, business_date, source, path, mtime)
    return {
        day: {source: path for source, (_, path) in sources.items()}
        for day, sources in staged.items()
    }
