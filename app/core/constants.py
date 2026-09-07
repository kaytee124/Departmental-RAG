"""Shared application constants."""

from enum import StrEnum


class Department(StrEnum):
    """Known department keys for the Department Router (PRD §6, §20; Phase 4 expands)."""

    FINANCE = "finance"
    REVENUE_ASSURANCE = "revenue_assurance"
    HR = "hr"
    BD = "bd"
    COMPLIANCE = "compliance"
    AUDIT = "audit"


KNOWN_DEPARTMENTS: frozenset[str] = frozenset(d.value for d in Department)

# Departments with Knowledge-folder RAG in Phase 4 (Finance deferred).
RAG_DEPARTMENTS: frozenset[str] = frozenset(
    {
        Department.HR.value,
        Department.BD.value,
        Department.COMPLIANCE.value,
        Department.AUDIT.value,
    }
)
