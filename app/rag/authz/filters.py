"""Authorization filters for RAG chunk visibility (in-memory + Postgres SQL)."""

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


def visibility_sql(
    auth: RetrievalAuthContext,
    *,
    table: str = "rag_chunks",
) -> tuple[str, dict[str, object]]:
    """SQL WHERE fragment matching `chunk_is_visible` (shared by dense + sparse legs)."""
    read_key = f"{auth.department_id}.read"
    params: dict[str, object] = {
        "auth_dept": auth.department_id,
        "auth_role": (auth.role_name or "").lower(),
        "has_dept_read": read_key in auth.permissions,
    }
    clause = f"""
    (
      {table}.access_level = 'public'
      OR (
        {table}.department_id = :auth_dept
        AND {table}.access_level = 'department'
      )
      OR (
        {table}.department_id = :auth_dept
        AND {table}.access_level IN ('role', 'restricted')
        AND (
          (
            ({table}.allowed_roles IS NULL OR cardinality({table}.allowed_roles) = 0)
            AND :has_dept_read
          )
          OR (
            {table}.allowed_roles IS NOT NULL
            AND cardinality({table}.allowed_roles) > 0
            AND lower(:auth_role) = ANY (
              SELECT lower(r) FROM unnest({table}.allowed_roles) AS r
            )
          )
        )
      )
      OR (
        {table}.department_id = :auth_dept
        AND {table}.access_level NOT IN ('public', 'department', 'role', 'restricted')
      )
    )
    """
    return clause, params


def visible_department_clause(auth: RetrievalAuthContext) -> dict:
    """Metadata filter hint: public OR caller's department."""
    return {
        "should": [
            {"access_level": "public"},
            {"department_id": auth.department_id},
        ]
    }
