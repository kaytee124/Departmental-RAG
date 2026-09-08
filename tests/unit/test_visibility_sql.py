"""Unit tests for shared RAG visibility SQL builder."""

from app.rag.authz.filters import RetrievalAuthContext, visibility_sql


def test_visibility_sql_includes_public_and_department() -> None:
    auth = RetrievalAuthContext(1, "hr", ("hr.read",), "User")
    clause, params = visibility_sql(auth)
    assert "access_level = 'public'" in clause
    assert "access_level = 'department'" in clause
    assert params["auth_dept"] == "hr"
    assert params["has_dept_read"] is True


def test_visibility_sql_restricted_without_read() -> None:
    auth = RetrievalAuthContext(1, "hr", (), "User")
    _clause, params = visibility_sql(auth)
    assert params["has_dept_read"] is False
