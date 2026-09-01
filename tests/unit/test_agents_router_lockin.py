"""Phase 1 lock-in: department router dispatch contract."""

import pytest
from app.agents.router import DepartmentRouter
from app.integrations.claude.client import MockClaudeClient
from app.shared.exceptions import UnknownDepartmentError


def test_agents_router_lockin_dispatch() -> None:
    router = DepartmentRouter(MockClaudeClient(), claude_mocked=True)
    assert router.registered_departments() == ["finance", "hr", "revenue_assurance"]
    for dept in ("finance", "revenue_assurance", "hr"):
        result = router.route(dept, "ping")
        assert result.department == dept
        assert dept in result.response
        assert result.citations == []
        assert result.claude_mocked is True


def test_agents_router_lockin_unknown() -> None:
    router = DepartmentRouter(MockClaudeClient(), claude_mocked=True)
    with pytest.raises(UnknownDepartmentError):
        router.route("procurement", "x")
