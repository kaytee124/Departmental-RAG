"""Shared application constants — seed defaults only (runtime depts live in DB)."""

from enum import StrEnum


class SeedDepartment(StrEnum):
    """Default department keys seeded by migration (not a runtime allowlist)."""

    FINANCE = "finance"
    REVENUE_ASSURANCE = "revenue_assurance"
    HR = "hr"
    BD = "bd"
    COMPLIANCE = "compliance"
    AUDIT = "audit"


# Backward-compatible alias used by specialized agent modules.
Department = SeedDepartment

# (key, display_name, rag_enabled) — all seeded departments have Knowledge RAG.
SEED_DEPARTMENTS: tuple[tuple[str, str, bool], ...] = (
    (SeedDepartment.FINANCE.value, "Finance", True),
    (SeedDepartment.REVENUE_ASSURANCE.value, "Revenue Assurance", True),
    (SeedDepartment.HR.value, "Human Resources", True),
    (SeedDepartment.BD.value, "Business Development", True),
    (SeedDepartment.COMPLIANCE.value, "Compliance", True),
    (SeedDepartment.AUDIT.value, "Audit", True),
)

SEED_RAG_DEPARTMENT_KEYS: frozenset[str] = frozenset(
    key for key, _name, rag in SEED_DEPARTMENTS if rag
)
