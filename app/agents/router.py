"""Department Router: validates department key and dispatches to the matching agent."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.agents.audit.agent import AuditAgent
from app.agents.base import Agent
from app.agents.bd.agent import BDAgent
from app.agents.compliance.agent import ComplianceAgent
from app.agents.finance.agent import FinanceAgent
from app.agents.hr.agent import HRAgent
from app.agents.rag_agent import RAGAgent
from app.agents.revenue_assurance.agent import RevenueAssuranceAgent
from app.integrations.claude.client import ClaudeClient
from app.schemas.agent import AgentQueryResponse
from app.shared.exceptions import UnknownDepartmentError

if TYPE_CHECKING:
    from app.rag.service import RAGService


class DepartmentRouter:
    """Registry-based dispatcher — adding a department = register a new agent module."""

    def __init__(
        self,
        claude_client: ClaudeClient,
        *,
        claude_mocked: bool = True,
        rag_service: RAGService,
    ) -> None:
        self._claude_mocked = claude_mocked
        agents: list[Agent] = [
            FinanceAgent(claude_client),
            RevenueAssuranceAgent(claude_client),
            HRAgent(claude_client, rag_service),
            BDAgent(claude_client, rag_service),
            ComplianceAgent(claude_client, rag_service),
            AuditAgent(claude_client, rag_service),
        ]
        self._registry: dict[str, Agent] = {a.department_key(): a for a in agents}

    def registered_departments(self) -> list[str]:
        return sorted(self._registry.keys())

    def get_agent(self, department: str) -> Agent:
        agent = self._registry.get(department)
        if agent is None:
            raise UnknownDepartmentError(department)
        return agent

    def route(
        self,
        department: str,
        query: str,
        *,
        user_id: int | None = None,
        permissions: list[str] | None = None,
        role_name: str | None = None,
    ) -> AgentQueryResponse:
        agent = self.get_agent(department)
        if isinstance(agent, RAGAgent):
            return agent.handle(
                query,
                claude_mocked=self._claude_mocked,
                user_id=user_id,
                permissions=permissions,
                role_name=role_name,
            )
        return agent.handle(query, claude_mocked=self._claude_mocked)
