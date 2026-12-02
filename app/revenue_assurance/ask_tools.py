"""Deterministic RA tools for the Run Ask agent (no LLM inside)."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from app.integrations.llm.tools import ToolSpec
from app.models.reconciliation import ReconciliationRun
from app.rag.schemas import SourceRef
from app.rag.service import RAGService
from app.revenue_assurance.explain import retrieve_policy
from app.revenue_assurance.schemas import FLAGS_SHEET_NAME
from app.revenue_assurance.workbook_grounding import (
    _all_source_sheet_titles,
    _name_column_indexes,
    _party_match,
    _row_cells,
    _sheet_title_for,
    _truncate,
    extract_flag_evidence,
    resolve_run_workbook,
)

_FLAG_LIMIT = 50
_SCAN_LIMIT = 20
_POLICY_LIMIT = 8


TOOL_SPECS: list[ToolSpec] = [
    ToolSpec(
        name="get_run_summary",
        description=(
            "Return this reconciliation run's status, report_kind, flag counts, "
            "sources present, and whether a workbook is on disk."
        ),
        input_schema={"type": "object", "properties": {}, "additionalProperties": False},
    ),
    ToolSpec(
        name="query_run_flags",
        description=(
            "Filter Layer-1 flag records for this run by flag_type, source, "
            "key substring, and/or absolute amount thresholds. Returns up to 50 rows."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "flag_type": {
                    "type": "string",
                    "description": "e.g. DUPLICATE, MISSING_IN_INTERPAY, AMOUNT_MISMATCH",
                },
                "source": {
                    "type": "string",
                    "description": "e.g. interpush, ghipss, ar_airteltigo",
                },
                "key_contains": {"type": "string"},
                "min_amount": {
                    "type": "number",
                    "description": "Keep flags whose absolute amount is >= this value",
                },
                "max_amount": {
                    "type": "number",
                    "description": "Keep flags whose absolute amount is <= this value",
                },
                "limit": {"type": "integer", "minimum": 1, "maximum": _FLAG_LIMIT},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="scan_workbook",
        description=(
            "Scan the run's generated workbook for cited Sheet1/source rows. "
            "Filter by party_name, key, source, min_amount, text_contains. "
            "Set group_identical=true to group rows that share the same amount "
            "(and key/party when present) and return groups with count>=2."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "party_name": {"type": "string"},
                "key": {"type": "string"},
                "source": {"type": "string"},
                "min_amount": {"type": "number"},
                "text_contains": {"type": "string"},
                "group_identical": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": _SCAN_LIMIT},
            },
            "additionalProperties": False,
        },
    ),
    ToolSpec(
        name="search_ra_policy",
        description=(
            "Search Revenue Assurance Knowledge/policy documents for passages "
            "relevant to the query (duplicates, amount mismatches, unmatched, etc.)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Policy search query"},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    ),
]


def _parse_amount(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    if isinstance(value, int | float | Decimal):
        try:
            return abs(Decimal(str(value)))
        except InvalidOperation:
            return None
    text = str(value).strip().replace(",", "")
    match = re.search(r"-?\d+(?:\.\d+)?", text)
    if not match:
        return None
    try:
        return abs(Decimal(match.group(0)))
    except InvalidOperation:
        return None


def _row_amount(cells: dict[str, str]) -> Decimal | None:
    for key, value in cells.items():
        lower = key.lower()
        if any(tok in lower for tok in ("amount", "net to customer", "withdrawn", "fcy")):
            parsed = _parse_amount(value)
            if parsed is not None:
                return parsed
    for value in cells.values():
        parsed = _parse_amount(value)
        if parsed is not None and parsed > 0:
            return parsed
    return None


def get_run_summary(
    run: ReconciliationRun, *, output_root: str | Path | None = None
) -> dict[str, Any]:
    workbook = resolve_run_workbook(run, output_root=output_root)
    return {
        "run_id": run.id,
        "run_date": str(run.run_date),
        "status": run.status,
        "report_kind": getattr(run, "report_kind", None) or "cashout",
        "flags_summary": dict(run.flags_summary or {}),
        "sources_present": [f.source_key for f in (run.files or [])],
        "workbook_available": workbook is not None,
        "workbook_name": workbook.name if workbook else None,
    }


def query_run_flags(
    run: ReconciliationRun,
    *,
    flag_type: str | None = None,
    source: str | None = None,
    key_contains: str | None = None,
    min_amount: float | None = None,
    max_amount: float | None = None,
    limit: int = _FLAG_LIMIT,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or _FLAG_LIMIT), _FLAG_LIMIT))
    rows: list[dict[str, Any]] = []
    for record in run.flags or []:
        if not isinstance(record, dict):
            continue
        if flag_type and str(record.get("flag") or "").upper() != flag_type.upper():
            continue
        if source and str(record.get("source") or "") != source:
            continue
        if key_contains and key_contains not in str(record.get("key") or ""):
            continue
        amount = _parse_amount(record.get("amount"))
        if min_amount is not None and (amount is None or amount < Decimal(str(min_amount))):
            continue
        if max_amount is not None and (amount is None or amount > Decimal(str(max_amount))):
            continue
        rows.append(
            {
                "flag": record.get("flag"),
                "source": record.get("source"),
                "key": record.get("key"),
                "row_number": record.get("row_number"),
                "amount": record.get("amount"),
                "detail": _truncate(record.get("detail")),
            }
        )
        if len(rows) >= limit:
            break
    return {"count": len(rows), "records": rows, "truncated": len(rows) >= limit}


def _scan_rows_with_filters(
    run: ReconciliationRun,
    *,
    party_name: str | None,
    key: str | None,
    source: str | None,
    min_amount: float | None,
    text_contains: str | None,
    limit: int,
    output_root: str | Path | None,
) -> list[dict[str, Any]]:
    # Reuse targeted extractor first when party/key/source present.
    evidence = extract_flag_evidence(
        run,
        query=None,
        source=source,
        key=key,
        party_name=party_name,
        output_root=output_root,
        max_rows=limit,
    )
    rows = list(evidence.rows)
    if (
        text_contains
        or min_amount is not None
        or (not rows and (min_amount is not None or text_contains))
    ):
        # Broader scan when amount/text filters need full sheet pass.
        rows = _broad_workbook_scan(
            run,
            party_name=party_name,
            key=key,
            source=source,
            min_amount=min_amount,
            text_contains=text_contains,
            limit=limit,
            output_root=output_root,
        )
    else:
        if min_amount is not None:
            threshold = Decimal(str(min_amount))
            rows = [
                r for r in rows if (_row_amount(r.get("cells") or {}) or Decimal("0")) >= threshold
            ]
        if text_contains:
            needle = text_contains.casefold()
            rows = [
                r
                for r in rows
                if needle in json.dumps(r.get("cells") or {}, ensure_ascii=True).casefold()
            ]
    return rows[:limit]


def _broad_workbook_scan(
    run: ReconciliationRun,
    *,
    party_name: str | None,
    key: str | None,
    source: str | None,
    min_amount: float | None,
    text_contains: str | None,
    limit: int,
    output_root: str | Path | None,
) -> list[dict[str, Any]]:
    path = resolve_run_workbook(run, output_root=output_root)
    if path is None:
        return []
    threshold = Decimal(str(min_amount)) if min_amount is not None else None
    needle = text_contains.casefold() if text_contains else None
    found: list[dict[str, Any]] = []
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        names = list(workbook.sheetnames)
        titles = []
        if FLAGS_SHEET_NAME in names:
            titles.append(FLAGS_SHEET_NAME)
        if source:
            titled = _sheet_title_for(names, source)
            if titled:
                titles.append(titled)
        else:
            titles.extend(_all_source_sheet_titles(names))

        for title in titles:
            if len(found) >= limit:
                break
            sheet = workbook[title]
            rows_iter = sheet.iter_rows(values_only=True)
            try:
                header_values = next(rows_iter)
            except StopIteration:
                continue
            headers = [str(v).strip() if v is not None else "" for v in header_values]
            # Sheet1 has multiple header blocks — detect remarks headers mid-scan.
            is_sheet1 = title == FLAGS_SHEET_NAME
            name_cols = _name_column_indexes(headers)
            excel_row = 1
            for values_tuple in rows_iter:
                excel_row += 1
                values = list(values_tuple)
                if not any(v is not None and str(v).strip() for v in values):
                    continue
                lower_vals = [str(v).strip().lower() if v is not None else "" for v in values]
                if is_sheet1 and any(h.startswith("remarks") for h in lower_vals):
                    headers = [str(v).strip() if v is not None else "" for v in values]
                    name_cols = _name_column_indexes(headers)
                    continue
                cells = _row_cells(headers, values, extra_indexes=name_cols)
                if not cells:
                    continue
                hay = json.dumps(cells, ensure_ascii=True)
                if party_name and not _party_match(hay, party_name):
                    continue
                if key and key not in hay:
                    continue
                if needle and needle not in hay.casefold():
                    continue
                amount = _row_amount(cells)
                if threshold is not None and (amount is None or amount < threshold):
                    continue
                found.append(
                    {
                        "sheet": title,
                        "excel_row": excel_row,
                        "citation": f"{title}!A{excel_row}",
                        "cells": cells,
                        "amount": str(amount) if amount is not None else None,
                    }
                )
                if len(found) >= limit:
                    break
    finally:
        workbook.close()
    return found


def scan_workbook(
    run: ReconciliationRun,
    *,
    party_name: str | None = None,
    key: str | None = None,
    source: str | None = None,
    min_amount: float | None = None,
    text_contains: str | None = None,
    group_identical: bool = False,
    limit: int = _SCAN_LIMIT,
    output_root: str | Path | None = None,
) -> dict[str, Any]:
    limit = max(1, min(int(limit or _SCAN_LIMIT), _SCAN_LIMIT))
    rows = _scan_rows_with_filters(
        run,
        party_name=party_name,
        key=key,
        source=source,
        min_amount=min_amount,
        text_contains=text_contains,
        limit=max(limit, _SCAN_LIMIT) if group_identical else limit,
        output_root=output_root,
    )
    citations = [str(r.get("citation")) for r in rows if r.get("citation")]
    if not group_identical:
        return {
            "count": len(rows),
            "rows": rows[:limit],
            "citations": citations[:limit],
            "truncated": len(rows) >= limit,
        }

    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        cells = row.get("cells") or {}
        amount = row.get("amount") or str(_row_amount(cells) or "")
        identity = key or party_name or cells.get("Merchant Name") or cells.get("To account") or ""
        group_key = f"{amount}|{identity}"
        groups[group_key].append(row)
    identical = [
        {
            "group_key": gk,
            "count": len(items),
            "amount": items[0].get("amount"),
            "citations": [i.get("citation") for i in items],
            "sample": items[0],
        }
        for gk, items in groups.items()
        if len(items) >= 2
    ]
    identical.sort(key=lambda g: (-int(g["count"]), str(g.get("amount") or "")))
    return {
        "identical_groups": identical[:limit],
        "group_count": len(identical),
        "citations": [c for g in identical[:limit] for c in (g.get("citations") or [])][:limit],
        "truncated": len(identical) > limit,
    }


def search_ra_policy(
    rag: RAGService,
    *,
    query: str,
    user_id: int,
    permissions: list[str],
    role_name: str | None,
) -> dict[str, Any]:
    hits = retrieve_policy(
        rag,
        user_id=user_id,
        permissions=permissions,
        role_name=role_name,
        queries=[query],
        top_k_per_query=_POLICY_LIMIT,
        max_hits=_POLICY_LIMIT,
    )
    passages = [
        {
            "filename": h.filename,
            "page": h.page,
            "section": h.section,
            "snippet": (h.content or "")[:400],
        }
        for h in hits
    ]
    return {"count": len(passages), "passages": passages}


def tool_sources_from_result(name: str, result: dict[str, Any]) -> list[SourceRef]:
    """Map tool JSON into citation SourceRefs for the API response."""
    sources: list[SourceRef] = []
    if name == "search_ra_policy":
        for passage in result.get("passages") or []:
            sources.append(
                SourceRef(
                    source=str(passage.get("filename") or "policy"),
                    snippet=str(passage.get("snippet") or "")[:240],
                    page=passage.get("page"),
                    section=passage.get("section"),
                )
            )
    elif name == "scan_workbook":
        for citation in result.get("citations") or []:
            sources.append(
                SourceRef(
                    source=f"workbook:{citation}", snippet=str(citation), page=None, section=None
                )
            )
        for group in result.get("identical_groups") or []:
            for citation in group.get("citations") or []:
                sources.append(
                    SourceRef(
                        source=f"workbook:{citation}",
                        snippet=f"identical group n={group.get('count')}",
                        page=None,
                        section=None,
                    )
                )
    return sources


ToolHandler = Callable[..., dict[str, Any]]


def build_tool_dispatcher(
    run: ReconciliationRun,
    *,
    rag: RAGService,
    user_id: int,
    permissions: list[str],
    role_name: str | None,
    output_root: str | Path | None = None,
) -> Callable[[str, dict[str, Any]], dict[str, Any]]:
    def dispatch(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        args = arguments or {}
        if name == "get_run_summary":
            return get_run_summary(run, output_root=output_root)
        if name == "query_run_flags":
            return query_run_flags(
                run,
                flag_type=args.get("flag_type"),
                source=args.get("source"),
                key_contains=args.get("key_contains"),
                min_amount=args.get("min_amount"),
                max_amount=args.get("max_amount"),
                limit=int(args.get("limit") or _FLAG_LIMIT),
            )
        if name == "scan_workbook":
            return scan_workbook(
                run,
                party_name=args.get("party_name"),
                key=args.get("key"),
                source=args.get("source"),
                min_amount=args.get("min_amount"),
                text_contains=args.get("text_contains"),
                group_identical=bool(args.get("group_identical")),
                limit=int(args.get("limit") or _SCAN_LIMIT),
                output_root=output_root,
            )
        if name == "search_ra_policy":
            query = str(args.get("query") or "").strip()
            if not query:
                return {"count": 0, "passages": [], "error": "query is required"}
            return search_ra_policy(
                rag,
                query=query,
                user_id=user_id,
                permissions=permissions,
                role_name=role_name,
            )
        return {"error": f"Unknown tool: {name}"}

    return dispatch
