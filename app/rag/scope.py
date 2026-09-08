"""Department query-scope guards — block off-topic and cross-department questions."""

from __future__ import annotations

import math
import re

# Phrases that are clearly not company-knowledge questions.
_GENERAL_OFFTOPIC = [
    re.compile(p, re.I)
    for p in (
        r"\bwhat time (is it|zone)\b",
        r"\bwhat(?:'s| is) the time\b",
        r"\bcurrent time\b",
        r"\btime in\s+\w+\b",
        r"\bweather\b",
        r"\btemperature\b",
        r"\bwho won\b",
        r"\bsports?\s+score\b",
        r"\bjoke\b",
        r"\brecipe\b",
        r"\bcook\b",
        r"\bstock price\b",
        r"\bcrypto(currency)?\b",
        r"\btranslate\b",
        r"\bwrite (me )?a poem\b",
        r"\bcapital of\b",
    )
]

# How users name each department in free text.
_DEPARTMENT_ALIASES: dict[str, tuple[str, ...]] = {
    "hr": ("hr", "human resources", "people ops", "people operations"),
    "bd": ("bd", "business development", "partnerships", "go-to-market", "gtm"),
    "compliance": ("compliance", "regulatory", "code of conduct"),
    "audit": ("audit", "internal audit", "controls testing"),
    "finance": ("finance", "accounting", "fp&a", "fpa"),
    "revenue_assurance": (
        "revenue assurance",
        "revenue_assurance",
        "recon",
        "reconciliation",
        "cashout",
    ),
}

# Topic cues strongly associated with a department (for cross-dept intent).
_DEPARTMENT_TOPICS: dict[str, tuple[str, ...]] = {
    "hr": (
        "leave",
        "benefits",
        "payroll",
        "handbook",
        "recruitment",
        "employment",
        "onboarding",
        "vacation",
        "pto",
        "maternity",
        "performance review",
    ),
    "bd": (
        "partnership",
        "pipeline",
        "mou",
        "prospect",
        "deal desk",
        "products bd",
        "product roadmap",
        "working on",
    ),
    "compliance": (
        "gift",
        "conflict of interest",
        "kyc",
        "aml",
        "sanctions",
        "policy breach",
    ),
    "audit": (
        "finding",
        "remediation",
        "control deficiency",
        "audit charter",
        "sox",
    ),
    "finance": ("budget", "forecast", "p&l", "pnl", "tax", "ledger"),
    "revenue_assurance": ("ghipss", "interpay", "mismatch", "ova", "flag"),
}


class OutOfScopeQueryError(Exception):
    """Raised when a query is outside the caller's department knowledge scope."""

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        self.message = message
        super().__init__(message)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _mentions_alias(query: str, aliases: tuple[str, ...]) -> bool:
    for alias in aliases:
        if " " in alias:
            if alias in query:
                return True
        else:
            if re.search(rf"\b{re.escape(alias)}\b", query):
                return True
    return False


def _aliases_for(dept: str) -> tuple[str, ...]:
    base = _DEPARTMENT_ALIASES.get(dept, ())
    auto = (dept, dept.replace("_", " "))
    # Preserve order, drop dupes
    return tuple(dict.fromkeys((*base, *auto)))


def validate_query_scope(
    department_id: str,
    query: str,
    *,
    known_department_keys: set[str] | frozenset[str] | None = None,
) -> None:
    """Reject obviously off-topic or other-department questions before retrieval."""
    q = _normalize(query)
    if len(q) < 2:
        raise OutOfScopeQueryError(
            "empty",
            "Please enter a question related to your department's documents.",
        )

    for pattern in _GENERAL_OFFTOPIC:
        if pattern.search(q):
            raise OutOfScopeQueryError(
                "general_knowledge",
                (
                    f"That question is outside {department_id.upper()} knowledge. "
                    "Ask about your department's policies or documents."
                ),
            )

    known = (
        set(known_department_keys)
        if known_department_keys is not None
        else set(_DEPARTMENT_ALIASES.keys())
    )
    # Always include static alias map keys so seeded cross-dept cues still work.
    known |= set(_DEPARTMENT_ALIASES.keys())

    own_aliases = _aliases_for(department_id)
    for other_dept in known:
        if other_dept == department_id:
            continue
        aliases = _aliases_for(other_dept)
        if _mentions_alias(q, aliases) and not _mentions_alias(q, own_aliases):
            raise OutOfScopeQueryError(
                "cross_department",
                (
                    f"This assistant only answers {department_id.upper()} questions. "
                    f"Questions about {other_dept.replace('_', ' ')} are out of scope."
                ),
            )

    # Foreign topic cues without any own-dept cue (e.g. HR asking BD "products working on")
    own_topics = _DEPARTMENT_TOPICS.get(department_id, ())
    has_own_topic = any(t in q for t in own_topics) or _mentions_alias(q, own_aliases)
    for other_dept, topics in _DEPARTMENT_TOPICS.items():
        if other_dept == department_id:
            continue
        if other_dept not in known:
            continue
        foreign_hit = any(t in q for t in topics)
        if foreign_hit and not has_own_topic and _mentions_alias(q, _aliases_for(other_dept)):
            raise OutOfScopeQueryError(
                "cross_department",
                (
                    f"This assistant only answers {department_id.upper()} questions. "
                    f"That looks like a {other_dept.replace('_', ' ')} topic."
                ),
            )


def cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def passes_relevance(
    *,
    query: str,
    hit_texts: list[str],
    embed_query: list[float],
    embed_texts: list[list[float]],
    min_score: float,
) -> bool:
    """True when at least one retrieved passage is semantically close enough to the query."""
    if not hit_texts or not embed_texts:
        return False
    best = 0.0
    for vec in embed_texts:
        best = max(best, cosine(embed_query, vec))
    return best >= min_score
