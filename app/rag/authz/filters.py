"""Build Qdrant / in-memory payload filters from user auth context."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RetrievalAuthContext:
    user_id: int
    department_id: str
    permissions: tuple[str, ...]
    role_name: str | None = None


def chunk_is_visible(
    chunk_department: str,
    access_level: str,
    allowed_roles: tuple[str, ...] | list[str],
    auth: RetrievalAuthContext,
) -> bool:
    """Pre-retrieval / post-filter authorization for a chunk payload."""
    level = (access_level or "department").lower()
    if level == "public":
        return True
    if level == "department":
        return chunk_department == auth.department_id
    if level in {"role", "restricted"}:
        if chunk_department != auth.department_id:
            return False
        if not allowed_roles:
            # Restricted with no role list → require department match only if user has *.read
            return f"{auth.department_id}.read" in auth.permissions
        role = (auth.role_name or "").lower()
        return role in {r.lower() for r in allowed_roles}
    # Unknown levels default to department scoping
    return chunk_department == auth.department_id


def visible_department_clause(auth: RetrievalAuthContext) -> dict:
    """Metadata filter hint: public OR caller's department."""
    return {
        "should": [
            {"access_level": "public"},
            {"department_id": auth.department_id},
        ]
    }
