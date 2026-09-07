"""Shared RAG-backed agent that answers via RAGService (citations included)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from app.agents.base import Agent
from app.integrations.claude.client import ClaudeClient
from app.schemas.agent import AgentQueryResponse, Citation

if TYPE_CHECKING:
    from app.rag.service import RAGService


class RAGAgent(Agent):
    """Department agent that routes questions through the RAG subsystem."""

    def __init__(self, claude_client: ClaudeClient, rag_service: RAGService) -> None:
        super().__init__(claude_client)
        self._rag = rag_service

    def handle(
        self,
        query: str,
        *,
        claude_mocked: bool = True,
        user_id: int | None = None,
        permissions: list[str] | None = None,
        role_name: str | None = None,
    ) -> AgentQueryResponse:
        result = self._rag.answer(
            user_id=user_id or 0,
            department_id=self.department_key(),
            query=query,
            permissions=permissions or [],
            role_name=role_name,
            system_prompt=self.system_prompt,
            claude_mocked=claude_mocked,
        )
        return AgentQueryResponse(
            department=self.department_key(),
            query=query,
            response=result.answer,
            citations=[Citation(source=s.source, snippet=s.snippet) for s in result.sources],
            model=result.model,
            stop_reason=result.stop_reason,
            claude_mocked=claude_mocked,
        )
