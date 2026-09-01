"""Shared application constants for Phase 1."""

from enum import StrEnum


class Department(StrEnum):
    """Known department keys for the Department Router (PRD §6, §20)."""

    FINANCE = "finance"
    REVENUE_ASSURANCE = "revenue_assurance"
    HR = "hr"


KNOWN_DEPARTMENTS: frozenset[str] = frozenset(d.value for d in Department)
