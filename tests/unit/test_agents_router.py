"""Unit tests for DepartmentRouter."""

import pytest
from app.agents.router import DepartmentRouter
from app.integrations.claude.client import MockClaudeClient
from app.rag.service import build_rag_service
from app.shared.exceptions import UnknownDepartmentError


@pytest.fixture
def router() -> DepartmentRouter:
    rag = build_rag_service()
    return DepartmentRouter(MockClaudeClient(), claude_mocked=True, rag_service=rag)


def test_dispatches_finance(router: DepartmentRouter) -> None:
    result = router.route("finance", "budget check")
    assert result.department == "finance"
    assert "finance" in result.response
    assert "budget check" in result.response
    assert result.citations == []
    assert result.claude_mocked is True


def test_dispatches_revenue_assurance(router: DepartmentRouter) -> None:
    result = router.route("revenue_assurance", "leakage")
    assert result.department == "revenue_assurance"
    assert "revenue_assurance" in result.response


def test_dispatches_hr(router: DepartmentRouter) -> None:
    result = router.route("hr", "leave policy")
    assert result.department == "hr"
    assert result.response
    assert result.claude_mocked is True


def test_dispatches_bd_compliance_audit(router: DepartmentRouter) -> None:
    for dept in ("bd", "compliance", "audit"):
        result = router.route(dept, "policy question")
        assert result.department == dept
        assert result.response


def test_rejects_unknown_department(router: DepartmentRouter) -> None:
    with pytest.raises(UnknownDepartmentError) as exc_info:
        router.route("procurement", "anything")
    assert exc_info.value.department == "procurement"


def test_registered_departments(router: DepartmentRouter) -> None:
    assert router.registered_departments() == [
        "audit",
        "bd",
        "compliance",
        "finance",
        "hr",
        "revenue_assurance",
    ]
