"""Deterministic answers for "which transactions…" questions about a run.

The Layer 2 assistant explains flags against policy. When an analyst instead
asks for the flagged transactions themselves ("which transactions showed up as
duplicated", "list the rows missing in Interpay"), the right answer is the
engine's own flag records, not a policy passage — so the API answers those
straight from ``reconciliation_runs.flags`` without a model call.

Two pieces:

* ``detect_flag_intent`` — keyword routing: a listing verb ("which", "list",
  "show", "how many", …) plus a flag-type cue ("duplicate", "missing in
  interpay", "mismatch", …). No cue + listing verb about "flags" means every
  type. Anything else is not a listing question and goes to the policy path.
* ``render_flag_listing`` — a Markdown table of the matching records (flag,
  source, key, row, amount, detail) with per-type counts, bounded by ``limit``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from app.models.reconciliation import ReconciliationRun
from app.revenue_assurance.flags import FlagType
from app.revenue_assurance.schemas import SHEET_NAMES, SourceKey

DEFAULT_LISTING_LIMIT = 50
MAX_LISTING_LIMIT = 200

_LISTING_VERBS = re.compile(
    r"\b(which|list|show|give|display|what (?:are|were|is|was)|how many|"
    r"identify|enumerate|print|tell me (?:which|what)|who)\b",
    re.IGNORECASE,
)
_TRANSACTION_WORDS = re.compile(
    r"\b(transactions?|rows?|records?|entries|items?|keys?|payouts?|cashouts?|"
    r"flags?|flagged|duplicates?|mismatch(?:es)?|missing|conflicts?)\b",
    re.IGNORECASE,
)

# Flag-type cues, checked in order (first match for overlapping phrases wins,
# so "missing in interpay" is tested before the bare "missing").
_FLAG_CUES: tuple[tuple[FlagType, re.Pattern[str]], ...] = (
    (FlagType.DUPLICATE, re.compile(r"duplicat|double[- ]?post|twice|repeated", re.IGNORECASE)),
    (
        FlagType.CONTROL_TOTAL_MISMATCH,
        re.compile(
            r"control[- ]total|totals? (?:do(?:es)? ?n[o']t|don't) (?:match|balance)|"
            r"column totals?|c40|difference between",
            re.IGNORECASE,
        ),
    ),
    (
        FlagType.STATUS_MISMATCH,
        re.compile(
            r"status (?:mis)?match|status differ|wrong status|" r"status mismatch",
            re.IGNORECASE,
        ),
    ),
    (
        FlagType.AMOUNT_MISMATCH,
        re.compile(
            r"amount (?:mis)?match|amount differ|wrong amount|"
            r"amounts? (?:do(?:es)? ?n[o']t|don't) (?:match|agree)",
            re.IGNORECASE,
        ),
    ),
    (
        FlagType.CONFLICT_AT_GATEWAY,
        re.compile(r"conflict ?at ?(?:the )?gateway|conflictatgw|gateway conflict", re.IGNORECASE),
    ),
    (
        FlagType.MISSING_IN_INTERPAY,
        re.compile(
            r"(?:missing|absent|not (?:found|present|in)|n/?a|unmatched)\s+(?:in|from|on)?\s*"
            r"(?:ip|interpay)\b|not in ip\b",
            re.IGNORECASE,
        ),
    ),
    (
        FlagType.MISSING_IN_COUNTERPARTY,
        re.compile(
            r"(?:missing|absent|not (?:found|present|in)|n/?a|unmatched)\s+(?:in|from|on)?\s*"
            r"(?:the )?(?:counterpart(?:y|ies)|ova|interpush|ghipss|ghipps|tcs|voda(?:fone)?|"
            r"ep ?voda|airtel(?:tigo)?|ar\b|ep ?remit|statement)",
            re.IGNORECASE,
        ),
    ),
)
_GENERIC_MISSING = re.compile(r"\b(missing|unmatched|absent|n/a)\b", re.IGNORECASE)
_GENERIC_MISMATCH = re.compile(r"\bmismatch(?:es|ed)?\b", re.IGNORECASE)
_ALL_FLAGS = re.compile(
    r"\b(all|every|each)\b.*\b(flags?|flagged|issues?|exceptions?)\b"
    r"|\b(flags?|flagged) (?:transactions?|rows?|items?)\b",
    re.IGNORECASE,
)

_SOURCE_CUES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (SourceKey.INTERPUSH.value, re.compile(r"interpush", re.IGNORECASE)),
    (SourceKey.EP_REMIT.value, re.compile(r"ep ?remit|remittance", re.IGNORECASE)),
    (SourceKey.GHIPSS.value, re.compile(r"ghips?s|ghipps|mtn|telecel", re.IGNORECASE)),
    (SourceKey.TCS.value, re.compile(r"\btcs\b", re.IGNORECASE)),
    (SourceKey.AR_AIRTELTIGO.value, re.compile(r"airtel|\bar\b", re.IGNORECASE)),
    (SourceKey.EP_VODA.value, re.compile(r"voda", re.IGNORECASE)),
)


@dataclass
class FlagIntent:
    """A resolved listing question: which flag types (empty = all) and optional source."""

    flag_types: list[FlagType] = field(default_factory=list)
    source: str | None = None

    @property
    def all_types(self) -> bool:
        return not self.flag_types


def mentioned_flag_types(query: str) -> list[FlagType]:
    """Flag types the question names (by cue phrase), in cue order. Empty if none."""
    text = " ".join((query or "").split())
    if not text:
        return []
    flag_types: list[FlagType] = []
    for flag_type, pattern in _FLAG_CUES:
        if pattern.search(text) and flag_type not in flag_types:
            flag_types.append(flag_type)
    if not flag_types:
        if _GENERIC_MISMATCH.search(text):
            flag_types = [FlagType.STATUS_MISMATCH, FlagType.AMOUNT_MISMATCH]
        elif _GENERIC_MISSING.search(text):
            flag_types = [FlagType.MISSING_IN_INTERPAY, FlagType.MISSING_IN_COUNTERPARTY]
    return flag_types


def detect_flag_intent(query: str) -> FlagIntent | None:
    """Return a FlagIntent when ``query`` asks to list flagged transactions, else None."""
    text = " ".join((query or "").split())
    if not text:
        return None
    wants_listing = bool(_LISTING_VERBS.search(text)) and bool(_TRANSACTION_WORDS.search(text))
    flag_types = mentioned_flag_types(text)

    if not flag_types and not (wants_listing and _ALL_FLAGS.search(text)):
        return None
    if not wants_listing:
        # A flag cue alone ("what does policy say about duplicates?") is a policy question.
        return None

    source = None
    for source_key, pattern in _SOURCE_CUES:
        if pattern.search(text):
            source = source_key
            break
    return FlagIntent(flag_types=flag_types, source=source)


def select_flag_records(
    run: ReconciliationRun,
    *,
    flag_types: list[FlagType] | None = None,
    source: str | None = None,
) -> list[dict[str, Any]]:
    wanted = {flag.value for flag in flag_types} if flag_types else None
    records: list[dict[str, Any]] = []
    for record in run.flags or []:
        if wanted is not None and str(record.get("flag")) not in wanted:
            continue
        if source and (record.get("source") or "") != source:
            continue
        records.append(record)
    return records


def _fmt_amount(value: Any) -> str:
    if value in (None, ""):
        return ""
    try:
        number = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return str(value)
    return f"{number:,.2f}"


def _source_label(source: str | None) -> str:
    if not source:
        return "Interpay"
    try:
        return SHEET_NAMES[SourceKey(source)].strip()
    except ValueError:
        return source


def _cell(value: Any) -> str:
    # The portal's Markdown renderer splits table rows on "|" without escape handling.
    text = "" if value is None else str(value)
    return text.replace("|", "/").replace("\n", " ")


def render_flag_listing(
    run: ReconciliationRun,
    intent: FlagIntent,
    *,
    limit: int = DEFAULT_LISTING_LIMIT,
) -> tuple[str, int]:
    """Markdown answer listing the matching flag records. Returns (text, total_matches)."""
    limit = max(1, min(limit, MAX_LISTING_LIMIT))
    records = select_flag_records(run, flag_types=intent.flag_types, source=intent.source)
    summary = {str(k): int(v) for k, v in (run.flags_summary or {}).items()}

    if intent.all_types:
        scope = "flagged transactions"
    else:
        scope = " / ".join(flag.value.replace("_", " ").lower() for flag in intent.flag_types)
    if intent.source:
        scope += f" on {_source_label(intent.source)}"

    if not records:
        counted = (
            sum(summary.get(flag.value, 0) for flag in intent.flag_types)
            if not intent.all_types
            else sum(summary.values())
        )
        if counted and intent.source:
            note = (
                f" The run has {counted} such flag(s) on other sources; drop the source "
                "name to see them all."
            )
        elif counted:
            note = " The stored flag records are capped; see Sheet1 of the workbook."
        else:
            note = ""
        return (
            f"Run #{run.id} ({run.run_date}) has no {scope}.{note}",
            0,
        )

    by_type: dict[str, int] = {}
    for record in records:
        kind = str(record.get("flag"))
        by_type[kind] = by_type.get(kind, 0) + 1
    shown = records[:limit]

    lines = [
        f"**Run #{run.id} ({run.run_date}) — {len(records)} {scope}**",
        "",
        "| # | Flag | Source | Key | Row | Amount | Detail |",
        "|---|---|---|---|---|---|---|",
    ]
    for idx, record in enumerate(shown, start=1):
        lines.append(
            "| "
            + " | ".join(
                (
                    str(idx),
                    _cell(str(record.get("flag", "")).replace("_", " ").title()),
                    _cell(_source_label(record.get("source"))),
                    _cell(record.get("key")),
                    _cell(record.get("row_number")),
                    _cell(_fmt_amount(record.get("amount"))),
                    _cell(record.get("detail")),
                )
            )
            + " |"
        )
    if len(records) > len(shown):
        lines.append("")
        lines.append(
            f"Showing the first {len(shown)} of {len(records)}; the full list is on Sheet1 "
            "of the workbook."
        )
    reported = (
        sum(summary.get(flag.value, 0) for flag in intent.flag_types)
        if not intent.all_types
        else sum(summary.values())
    )
    if not intent.source and reported > len(records):
        lines.append("")
        lines.append(
            f"The run raised {reported:,} such flags but only {len(records):,} records are "
            "stored on the run; Sheet1 of the workbook has every row."
        )
    reported = (
        sum(summary.get(flag.value, 0) for flag in intent.flag_types)
        if not intent.all_types
        else sum(summary.values())
    )
    if not intent.source and reported > len(records):
        lines.append("")
        lines.append(
            f"The run raised {reported:,} such flags but only {len(records):,} records are "
            "stored on the run; Sheet1 of the workbook has every row."
        )
    if len(by_type) > 1:
        lines.append("")
        lines.append(
            "Counts: "
            + ", ".join(f"{k.replace('_', ' ').title()} {v}" for k, v in sorted(by_type.items()))
        )
    lines.append("")
    lines.append(
        "Row numbers refer to the source export; every flagged row is also pasted on "
        "Sheet1 of the generated workbook with a remark."
    )
    return "\n".join(lines), len(records)
