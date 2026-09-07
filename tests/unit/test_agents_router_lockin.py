"""Phase 1/4 lock-in: department router dispatch contract."""

import pytest
from app.agents.router import DepartmentRouter
from app.integrations.claude.client import MockClaudeClient
from app.rag.service import build_rag_service
from app.shared.exceptions import UnknownDepartmentError


def test_agents_router_lockin_dispatch() -> None:
    router = DepartmentRouter(
        MockClaudeClient(),
        claude_mocked=True,
        rag_service=build_rag_service(),
    )
    assert router.registered_departments() == [
        "audit",
        "bd",
        "compliance",
        "finance",
        "hr",
        "revenue_assurance",
    ]
    for dept in ("finance", "revenue_assurance", "hr", "bd", "compliance", "audit"):
        result = router.route(dept, "ping")
        assert result.department == dept
        assert result.response
        assert result.claude_mocked is True


def test_agents_router_lockin_unknown() -> None:
    router = DepartmentRouter(
        MockClaudeClient(),
        claude_mocked=True,
        rag_service=build_rag_service(),
    )
    with pytest.raises(UnknownDepartmentError):
        router.route("procurement", "x")
