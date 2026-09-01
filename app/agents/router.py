"""Department Router: validates department key and dispatches to the matching agent."""

from __future__ import annotations

from app.agents.base import Agent
from app.agents.finance.agent import FinanceAgent
from app.agents.hr.agent import HRAgent
from app.agents.revenue_assurance.agent import RevenueAssuranceAgent
from app.integrations.claude.client import ClaudeClient
from app.schemas.agent import AgentQueryResponse
from app.shared.exceptions import UnknownDepartmentError


class DepartmentRouter:
    """Registry-based dispatcher — adding a department = register a new agent module."""

    def __init__(self, claude_client: ClaudeClient, *, claude_mocked: bool = True) -> None:
        self._claude_mocked = claude_mocked
        agents: list[Agent] = [
            FinanceAgent(claude_client),
            RevenueAssuranceAgent(claude_client),
            HRAgent(claude_client),
        ]
        self._registry: dict[str, Agent] = {a.department_key(): a for a in agents}

    def registered_departments(self) -> list[str]:
        return sorted(self._registry.keys())

    def get_agent(self, department: str) -> Agent:
        agent = self._registry.get(department)
        if agent is None:
            raise UnknownDepartmentError(department)
        return agent

    def route(self, department: str, query: str) -> AgentQueryResponse:
        agent = self.get_agent(department)
        return agent.handle(query, claude_mocked=self._claude_mocked)
