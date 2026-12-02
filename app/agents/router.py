"""Department Router: specialized agents + dynamic RAG fallback for DB departments."""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.orm import Session

from app.agents.audit.agent import AuditAgent
from app.agents.base import Agent
from app.agents.bd.agent import BDAgent
from app.agents.compliance.agent import ComplianceAgent
from app.agents.finance.agent import FinanceAgent
from app.agents.hr.agent import HRAgent
from app.agents.rag_agent import RAGAgent
from app.agents.revenue_assurance.agent import RevenueAssuranceAgent
from app.auth import department_service
from app.integrations.claude.client import ClaudeClient
from app.schemas.agent import AgentQueryResponse
from app.shared.exceptions import UnknownDepartmentError

if TYPE_CHECKING:
    from app.rag.service import RAGService


class DepartmentRouter:
    """Registry + DB-backed fallback — new rag_enabled depts need no agent module."""

    def __init__(
        self,
        claude_client: ClaudeClient,
        *,
        claude_mocked: bool = True,
        rag_service: RAGService,
    ) -> None:
        self._claude = claude_client
        self._claude_mocked = claude_mocked
        self._rag = rag_service
        agents: list[Agent] = [
            FinanceAgent(claude_client),
            RevenueAssuranceAgent(claude_client),
            HRAgent(claude_client, rag_service),
            BDAgent(claude_client, rag_service),
            ComplianceAgent(claude_client, rag_service),
            AuditAgent(claude_client, rag_service),
        ]
        self._registry: dict[str, Agent] = {a.department_key(): a for a in agents}
        self._dynamic: dict[str, RAGAgent] = {}

    def registered_departments(self) -> list[str]:
        return sorted(self._registry.keys())

    def _dynamic_rag_agent(self, department_key: str) -> RAGAgent:
        cached = self._dynamic.get(department_key)
        if cached is not None:
            return cached
        agent = RAGAgent(
            self._claude,
            self._rag,
            department_key=department_key,
            name=f"{department_key} Agent",
            system_prompt=(
                f"You are the {department_key} department knowledge assistant. "
                "Answer using only the retrieved knowledge context. Cite sources. "
                "If the context is insufficient, say you do not know."
            ),
        )
        self._dynamic[department_key] = agent
        return agent

    def get_agent(self, department: str, *, db: Session | None = None) -> Agent:
        agent = self._registry.get(department)
        if agent is not None:
            return agent

        if db is not None:
            dept = department_service.get_active_department_by_key(db, department)
            if dept is not None and dept.rag_enabled:
                return self._dynamic_rag_agent(department)

        raise UnknownDepartmentError(department)

    def route(
        self,
        department: str,
        query: str,
        *,
        db: Session | None = None,
        user_id: int | None = None,
        permissions: list[str] | None = None,
        role_name: str | None = None,
        llm: str | None = None,
        top_k: int | None = None,
    ) -> AgentQueryResponse:
        agent = self.get_agent(department, db=db)
        if isinstance(agent, RAGAgent):
            return agent.handle(
                query,
                claude_mocked=self._claude_mocked,
                user_id=user_id,
                permissions=permissions,
                role_name=role_name,
                llm=llm,
                top_k=top_k,
            )
        return agent.handle(query, claude_mocked=self._claude_mocked)
