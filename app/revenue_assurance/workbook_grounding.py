"""Targeted Ask/Explain grounding from generated reconciliation workbooks.

Opens the run's sandboxed ``.xlsx``, finds Sheet1 / source-sheet rows that match
the analyst question (source, join key, export row, or customer/merchant name),
and returns bounded cited cell snippets for the Claude prompt. Never attaches
workbook bytes.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from app.core.config import get_settings
from app.models.reconciliation import ReconciliationRun
from app.revenue_assurance.report_download import (
    UnsafeReportPathError,
    resolve_report_file,
)
from app.revenue_assurance.schemas import FLAGS_SHEET_NAME, SHEET_NAMES, SourceKey

_MAX_CELL_CHARS = 120
_MAX_COLS = 12
_DEFAULT_MAX_ROWS = 8
_PARTY_MAX_ROWS = 20

# Cashout sheet titles + OVA lowercase / AT sheet names.
_SOURCE_SHEETS: dict[str, tuple[str, ...]] = {
    SourceKey.INTERPAY.value: ("Interpay", "interpay"),
    SourceKey.INTERPUSH.value: ("Interpush", "interpush"),
    SourceKey.EP_REMIT.value: ("EP Remit", "epremit"),
    SourceKey.GHIPSS.value: ("GHIPSS", "ghipss"),
    SourceKey.TCS.value: ("TCS", "tcs"),
    SourceKey.AR_AIRTELTIGO.value: ("AR", "AT"),
    SourceKey.EP_VODA.value: ("EP Voda- cashout ", "telecel"),
}

_SOURCE_ALIASES: tuple[tuple[str, str], ...] = (
    ("airtel tigo", SourceKey.AR_AIRTELTIGO.value),
    ("airteltigo", SourceKey.AR_AIRTELTIGO.value),
    ("airtel", SourceKey.AR_AIRTELTIGO.value),
    ("interpush", SourceKey.INTERPUSH.value),
    ("ep remit", SourceKey.EP_REMIT.value),
    ("epremit", SourceKey.EP_REMIT.value),
    ("ghipss", SourceKey.GHIPSS.value),
    ("ghippss", SourceKey.GHIPSS.value),
    ("telecel", SourceKey.EP_VODA.value),
    ("ep voda", SourceKey.EP_VODA.value),
    ("epvodafone", SourceKey.EP_VODA.value),
    ("voda", SourceKey.EP_VODA.value),
    ("interpay", SourceKey.INTERPAY.value),
    ("tcs", SourceKey.TCS.value),
)

_NAME_HEADER_HINTS = (
    "merchant name",
    "customer",
    "from name",
    "to name",
    "to account",
    "from",
    "to",
    "name",
)


@dataclass(frozen=True)
class EvidenceQuery:
    source: str | None = None
    key: str | None = None
    row_number: int | None = None
    party_name: str | None = None


@dataclass(frozen=True)
class WorkbookEvidence:
    """Cited workbook snippets for Ask/Explain."""

    workbook_path: Path | None = None
    citations: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    implemented: bool = True


def resolve_run_workbook(
    run: ReconciliationRun,
    *,
    output_root: str | Path | None = None,
) -> Path | None:
    """Return the on-disk workbook for this run's ``report_kind``, if sandboxed."""
    root = output_root if output_root is not None else get_settings().recon_output_dir
    kind = getattr(run, "report_kind", None) or "cashout"
    if kind == "summary":
        candidates = (getattr(run, "summary_report_path", None),)
    elif kind == "status_update":
        candidates = (getattr(run, "status_report_path", None),)
    else:
        candidates = (getattr(run, "report_path", None),)
    for path in candidates:
        if not path:
            continue
        try:
            return resolve_report_file(path, output_root=root)
        except (FileNotFoundError, UnsafeReportPathError):
            continue
    return None


def _extract_party_name(text: str) -> tuple[str | None, str]:
    """Return (party_name, text_with_party_span_removed) for cleaner key parsing."""
    patterns = (
        r"""\b(?:for\s+(?:this\s+)?)?customer\s*[,:]?\s*["']([^"']{1,80})["']""",
        r"""\bmerchant(?:\s+name)?\s*[,:=]?\s*["']([^"']{1,80})["']""",
        r"""\bcustomer(?:\s+name)?\s*[,:=]?\s*["']([^"']{1,80})["']""",
        r"""\bparty\s*[,:=]?\s*["']([^"']{1,80})["']""",
    )
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            name = match.group(1).strip()
            cleaned = (text[: match.start()] + " " + text[match.end() :]).strip()
            return name, cleaned

    # Fallback: quoted multi-word / alphabetic name (not a bare key like "9010").
    quoted = re.search(r"""["']([A-Za-z][^"']{1,80})["']""", text)
    if quoted:
        name = quoted.group(1).strip()
        if re.fullmatch(r"[A-Za-z0-9._-]+", name) and name.replace(".", "").isdigit():
            return None, text
        # Single-token all-digit keys already excluded; allow "Alpha Merchant", "JOHN DOE".
        if " " in name or re.search(r"[A-Za-z]", name):
            cleaned = (text[: quoted.start()] + " " + text[quoted.end() :]).strip()
            return name, cleaned
    return None, text


def parse_evidence_query(query: str | None) -> EvidenceQuery:
    """Extract source / key / row / party-name hints from a free-form analyst question."""
    if not query or not query.strip():
        return EvidenceQuery()
    text = query.strip()
    party_name, text = _extract_party_name(text)
    lower = text.lower()

    source: str | None = None
    for alias, source_key in _SOURCE_ALIASES:
        if alias in lower:
            source = source_key
            break
    if source is None and re.search(r"(?<![a-z])ar(?![a-z])", lower):
        source = SourceKey.AR_AIRTELTIGO.value

    row_number: int | None = None
    row_match = re.search(
        r"\b(?:row(?:_number)?|excel\s*row|sheet\s*row)\s*[#:=]?\s*(\d+)\b",
        lower,
    )
    if row_match:
        row_number = int(row_match.group(1))

    key: str | None = None
    key_match = re.search(
        r"""\b(?:key|id|ref(?:erence)?|txn|transaction\s+id)\s*[#:=]?\s*["']?([A-Za-z0-9._-]+)["']?""",
        text,
        flags=re.IGNORECASE,
    )
    if key_match:
        key = key_match.group(1)
    else:
        quoted = re.search(r"""["']([A-Za-z0-9._-]{2,})["']""", text)
        if quoted:
            key = quoted.group(1)
        elif source and row_number is None and party_name is None:
            bare = re.search(r"(?<![A-Za-z0-9._-])(\d{3,})(?![A-Za-z0-9._-])", text)
            if bare:
                key = bare.group(1)

    return EvidenceQuery(source=source, key=key, row_number=row_number, party_name=party_name)


def _truncate(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("\n", " ").strip()
    if len(text) > _MAX_CELL_CHARS:
        return text[: _MAX_CELL_CHARS - 1] + "…"
    return text


def _row_cells(
    headers: list[str],
    values: list[Any],
    *,
    extra_indexes: list[int] | None = None,
) -> dict[str, str]:
    cells: dict[str, str] = {}
    indexes = list(range(min(_MAX_COLS, len(headers))))
    for idx in extra_indexes or []:
        if idx not in indexes and 0 <= idx < len(headers):
            indexes.append(idx)
    for idx in indexes:
        label = headers[idx] or f"col_{idx + 1}"
        raw = values[idx] if idx < len(values) else None
        if raw is None or raw == "":
            continue
        text = _truncate(raw)
        if text.startswith("="):
            continue
        cells[str(label)] = text
    return cells


def _name_column_indexes(headers: list[str]) -> list[int]:
    indexes: list[int] = []
    for idx, header in enumerate(headers):
        lower = (header or "").strip().lower()
        if not lower:
            continue
        if any(hint in lower for hint in _NAME_HEADER_HINTS):
            indexes.append(idx)
    return indexes


def _party_match(haystack: str, party_name: str) -> bool:
    return party_name.casefold() in haystack.casefold()


def _sheet_title_for(workbook_names: list[str], source_key: str | None) -> str | None:
    if not source_key:
        return None
    for candidate in _SOURCE_SHEETS.get(source_key, ()):
        if candidate in workbook_names:
            return candidate
    try:
        display = SHEET_NAMES.get(SourceKey(source_key))
    except ValueError:
        display = None
    if display and display in workbook_names:
        return display
    return None


def _all_source_sheet_titles(workbook_names: list[str]) -> list[str]:
    titles: list[str] = []
    seen: set[str] = set()
    for source_key in _SOURCE_SHEETS:
        title = _sheet_title_for(workbook_names, source_key)
        if title and title not in seen:
            seen.add(title)
            titles.append(title)
    return titles


def _flags_from_run(
    run: ReconciliationRun,
    *,
    source: str | None,
    key: str | None,
    row_number: int | None,
    query: str | None,
    party_name: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    records = list(getattr(run, "flags", None) or [])
    lower_q = (query or "").lower()
    matched: list[dict[str, Any]] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        rec_source = record.get("source")
        rec_key = record.get("key")
        rec_row = record.get("row_number")
        if source and rec_source != source:
            continue
        if key is not None and str(rec_key) != str(key):
            continue
        if row_number is not None and rec_row != row_number:
            continue
        if party_name:
            blob = " ".join(
                str(record.get(field) or "")
                for field in ("source", "key", "detail", "flag", "remarks")
            )
            # Flags rarely carry merchant names; do not exclude on party alone.
            if key is None and source is None and row_number is None:
                pass
        elif not source and not key and row_number is None and lower_q:
            blob = " ".join(
                str(record.get(field) or "")
                for field in ("source", "key", "detail", "flag", "remarks")
            ).lower()
            if lower_q not in blob and not any(
                token and token in blob for token in lower_q.split() if len(token) > 3
            ):
                continue
        matched.append(record)
        if len(matched) >= limit:
            break
    if matched:
        return matched
    if not source and key is None and row_number is None and not party_name:
        return [r for r in records if isinstance(r, dict)][:limit]
    return matched


def _find_sheet1_rows(
    sheet: Worksheet,
    *,
    keys: set[str],
    party_name: str | None,
    max_rows: int,
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    headers: list[str] = []
    row_idx = 0
    for row in sheet.iter_rows(values_only=True):
        row_idx += 1
        values = list(row)
        if not any(v is not None and str(v).strip() for v in values):
            continue
        lower_vals = [str(v).strip().lower() if v is not None else "" for v in values]
        if any(h.startswith("remarks") for h in lower_vals):
            headers = [str(v).strip() if v is not None else "" for v in values]
            continue
        if not headers:
            continue
        haystack = " ".join(str(v) for v in values if v is not None)
        if party_name:
            if not _party_match(haystack, party_name):
                continue
        elif keys:
            if not any(k and k in haystack for k in keys):
                continue
        else:
            remarks = values[len(headers) - 1] if values else None
            if remarks is None or not str(remarks).strip():
                continue
        name_cols = _name_column_indexes(headers)
        cells = _row_cells(headers, values, extra_indexes=name_cols)
        if not cells:
            continue
        citation = f"{FLAGS_SHEET_NAME}!A{row_idx}"
        found.append(
            {
                "sheet": FLAGS_SHEET_NAME,
                "excel_row": row_idx,
                "citation": citation,
                "cells": cells,
            }
        )
        if len(found) >= max_rows:
            break
    return found


def _find_source_sheet_rows(
    sheet: Worksheet,
    sheet_name: str,
    *,
    key: str | None,
    row_number: int | None,
    party_name: str | None,
    max_rows: int,
) -> list[dict[str, Any]]:
    rows_iter = sheet.iter_rows(values_only=True)
    try:
        header_values = next(rows_iter)
    except StopIteration:
        return []
    headers = [str(v).strip() if v is not None else "" for v in header_values]
    name_cols = _name_column_indexes(headers) if party_name else []
    found: list[dict[str, Any]] = []
    excel_row = 1
    for values_tuple in rows_iter:
        excel_row += 1
        values = list(values_tuple)
        if row_number is not None and excel_row != row_number:
            continue
        if party_name:
            if name_cols:
                name_hay = " ".join(
                    str(values[i]) for i in name_cols if i < len(values) and values[i] is not None
                )
            else:
                name_hay = " ".join(str(v) for v in values if v is not None)
            if not _party_match(name_hay, party_name):
                continue
        elif key is not None:
            haystack = " ".join(str(v) for v in values if v is not None)
            if key not in haystack and row_number is None:
                continue
        elif row_number is None:
            continue
        cells = _row_cells(headers, values, extra_indexes=name_cols)
        if not cells:
            continue
        citation = f"{sheet_name}!A{excel_row}"
        found.append(
            {
                "sheet": sheet_name,
                "excel_row": excel_row,
                "citation": citation,
                "cells": cells,
            }
        )
        if len(found) >= max_rows:
            break
    return found


def extract_flag_evidence(
    run: ReconciliationRun,
    *,
    query: str | None = None,
    source: str | None = None,
    key: str | None = None,
    row_number: int | None = None,
    party_name: str | None = None,
    output_root: str | Path | None = None,
    max_rows: int | None = None,
) -> WorkbookEvidence:
    """Load bounded Sheet1 / source-sheet rows matching the question or DB flags."""
    workbook_path = resolve_run_workbook(run, output_root=output_root)
    parsed = parse_evidence_query(query)
    source = source or parsed.source
    key = key if key is not None else parsed.key
    row_number = row_number if row_number is not None else parsed.row_number
    party_name = party_name or parsed.party_name
    if max_rows is None:
        max_rows = _PARTY_MAX_ROWS if party_name else _DEFAULT_MAX_ROWS

    if workbook_path is None:
        return WorkbookEvidence(implemented=True)

    flag_hits = _flags_from_run(
        run,
        source=source,
        key=key,
        row_number=row_number,
        query=query,
        party_name=party_name,
        limit=max_rows,
    )
    keys: set[str] = set()
    if key:
        keys.add(str(key))
    sources: set[str] = set()
    if source:
        sources.add(source)
    row_numbers: set[int] = set()
    if row_number is not None:
        row_numbers.add(row_number)
    for record in flag_hits:
        if record.get("key") is not None:
            keys.add(str(record["key"]))
        if record.get("source"):
            sources.add(str(record["source"]))
        if isinstance(record.get("row_number"), int):
            row_numbers.add(int(record["row_number"]))

    evidence_rows: list[dict[str, Any]] = []
    citations: list[str] = []

    def _add(items: list[dict[str, Any]]) -> None:
        nonlocal evidence_rows, citations
        for item in items:
            if item["citation"] in citations:
                continue
            evidence_rows.append(item)
            citations.append(item["citation"])
            if len(evidence_rows) >= max_rows:
                return

    workbook = load_workbook(workbook_path, read_only=True, data_only=False)
    try:
        names = list(workbook.sheetnames)
        if FLAGS_SHEET_NAME in names and (keys or flag_hits or party_name):
            _add(
                _find_sheet1_rows(
                    workbook[FLAGS_SHEET_NAME],
                    keys=keys,
                    party_name=party_name,
                    max_rows=max_rows - len(evidence_rows),
                )
            )

        if len(evidence_rows) < max_rows:
            if party_name:
                sheet_titles = _all_source_sheet_titles(names)
                if source:
                    titled = _sheet_title_for(names, source)
                    sheet_titles = [titled] if titled else sheet_titles
            else:
                source_keys = list(sources) or ([source] if source else [])
                sheet_titles = [t for t in (_sheet_title_for(names, sk) for sk in source_keys) if t]

            for title in sheet_titles:
                if len(evidence_rows) >= max_rows:
                    break
                remaining = max_rows - len(evidence_rows)
                if party_name:
                    _add(
                        _find_source_sheet_rows(
                            workbook[title],
                            title,
                            key=None,
                            row_number=row_number,
                            party_name=party_name,
                            max_rows=remaining,
                        )
                    )
                    continue
                targets = sorted(row_numbers) if row_numbers else [None]
                for target_row in targets:
                    _add(
                        _find_source_sheet_rows(
                            workbook[title],
                            title,
                            key=key or (next(iter(keys)) if len(keys) == 1 else None),
                            row_number=target_row,
                            party_name=None,
                            max_rows=remaining,
                        )
                    )
                    if len(evidence_rows) >= max_rows:
                        break
    finally:
        workbook.close()

    return WorkbookEvidence(
        workbook_path=workbook_path,
        citations=citations,
        rows=evidence_rows,
        implemented=True,
    )


def format_workbook_evidence(evidence: WorkbookEvidence) -> str:
    """Render evidence rows for the Claude user message."""
    if not evidence.rows:
        return ""
    lines = ["Workbook evidence (cited cells from this run's generated report):"]
    for item in evidence.rows:
        payload = json.dumps(item.get("cells") or {}, ensure_ascii=True, default=str)
        lines.append(f"- {item['citation']}: {payload}")
    return "\n".join(lines)
