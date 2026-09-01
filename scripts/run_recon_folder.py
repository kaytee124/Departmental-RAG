"""Reconcile a folder of source exports without the API or database.

Example:
    uv run python scripts/run_recon_folder.py \\
        --dir "CASHOUT REPORT FOR 05.08.2026" --date 2026-08-05
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

from app.core.config import Settings
from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.ingestion.source_detector import (
    detect_source,
    extract_business_date,
    is_supported_file,
)
from app.revenue_assurance.report_builder import build_report
from app.revenue_assurance.runner import reconcile_files
from app.revenue_assurance.schemas import SourceKey


def collect_files(
    folder: Path, run_date: date, pattern_map: dict[str, list[str]]
) -> dict[SourceKey, Path]:
    """Map each supported file to a source. Dateless names (AirtelTigo.xlsx)
    are assigned to ``run_date``; dated files that belong to another day are
    skipped. Latest mtime wins when two files claim the same source."""
    staged: dict[SourceKey, tuple[float, Path]] = {}
    for path in sorted(folder.iterdir()):
        if not path.is_file() or not is_supported_file(path):
            continue
        source = detect_source(path.name, pattern_map)
        if source is None:
            continue
        file_date = extract_business_date(path.name)
        if file_date is not None and file_date != run_date:
            continue
        mtime = path.stat().st_mtime
        existing = staged.get(source)
        if existing is None or mtime > existing[0]:
            staged[source] = (mtime, path)
    return {source: path for source, (_, path) in staged.items()}


def _flags_summary(flags: list) -> dict[str, int]:
    summary = {flag_type.value: 0 for flag_type in FlagType}
    for record in flags:
        summary[record.flag.value] += 1
    return {key: count for key, count in summary.items() if count}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run cashout reconciliation on a folder of exports"
    )
    parser.add_argument("--dir", required=True, type=Path, help="Folder of source export files")
    parser.add_argument(
        "--date",
        required=True,
        type=date.fromisoformat,
        help="Business date (YYYY-MM-DD)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output workbook path (default: GENERATED_CASHOUT_RECON_DD.MM.YYYY.xlsx in --dir)",
    )
    args = parser.parse_args(argv)

    folder: Path = args.dir
    if not folder.is_dir():
        print(f"Folder not found: {folder}", file=sys.stderr)
        return 1

    settings = Settings()
    files = collect_files(folder, args.date, settings.recon_filename_pattern_map())
    if not files:
        print(f"No source files detected in {folder} for {args.date}", file=sys.stderr)
        return 1

    print("Staged files:")
    for source in sorted(files, key=lambda item: item.value):
        print(f"  {source.value}: {files[source].name}")

    result = reconcile_files(files, settings)
    out_path = args.out or folder / f"GENERATED_CASHOUT_RECON_{args.date:%d.%m.%Y}.xlsx"
    build_report(
        out_path,
        run_date=args.date,
        interpay_rows=result.interpay_rows,
        outcomes=result.outcomes,
        lines=result.lines,
        flags=result.flags,
    )

    print()
    print("Row counts:")
    for source, counts in result.row_counts.items():
        print(f"  {source}: total={counts['total']} internal={counts['internal']}")
    print()
    print("Flags:", _flags_summary(result.flags) or "(none)")
    print()
    print("Reconciliation cells:")
    for cell, value in result.lines.cells().items():
        print(f"  {cell} = {value}")
    print()
    print(f"Wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
