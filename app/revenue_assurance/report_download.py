"""Safe resolution of reconciliation workbook paths for download endpoints."""

from __future__ import annotations

from pathlib import Path


class UnsafeReportPathError(ValueError):
    """Stored report path escapes the configured output directory."""


def resolve_report_file(path: str | None, *, output_root: str | Path) -> Path:
    """Return an existing file path that resolves under ``output_root``.

    Rejects missing paths and any path that escapes the reports directory
    (symlink / ``..`` traversal). Callers map failures to HTTP 404.
    """
    if not path or not str(path).strip():
        raise FileNotFoundError("report path is empty")
    root = Path(output_root).resolve()
    candidate = Path(path).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise UnsafeReportPathError(
            f"report path {candidate} is outside output root {root}"
        ) from exc
    if not candidate.is_file():
        raise FileNotFoundError(str(candidate))
    return candidate
