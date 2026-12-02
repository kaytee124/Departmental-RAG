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

    name = "RAG Agent"
    system_prompt = (
        "You are a department knowledge assistant. Answer using only the retrieved "
        "knowledge context. Cite sources. If the context is insufficient, say you do not know."
    )

    def __init__(
        self,
        claude_client: ClaudeClient,
        rag_service: RAGService,
        *,
        department_key: str | None = None,
        name: str | None = None,
        system_prompt: str | None = None,
    ) -> None:
        super().__init__(claude_client)
        self._rag = rag_service
        self._department_key = department_key
        if name is not None:
            self.name = name
        if system_prompt is not None:
            self.system_prompt = system_prompt

    def department_key(self) -> str:
        if self._department_key:
            return self._department_key
        raise NotImplementedError("department_key must be set or overridden")

    def handle(
        self,
        query: str,
        *,
        claude_mocked: bool = True,
        user_id: int | None = None,
        permissions: list[str] | None = None,
        role_name: str | None = None,
        llm: str | None = None,
        top_k: int | None = None,
    ) -> AgentQueryResponse:
        from app.rag.service import AskLlm

        choice: AskLlm | None = llm if llm in ("ollama", "claude") else None
        result = self._rag.answer(
            user_id=user_id or 0,
            department_id=self.department_key(),
            query=query,
            permissions=permissions or [],
            role_name=role_name,
            system_prompt=self.system_prompt,
            claude_mocked=claude_mocked,
            llm=choice,
            top_k=top_k,
        )
        selected = choice or self._rag.ask_llm_default
        writer_mocked = claude_mocked if selected == "claude" else False
        return AgentQueryResponse(
            department=self.department_key(),
            query=query,
            response=result.answer,
            citations=[
                Citation(source=s.source, snippet=s.snippet, page=s.page, section=s.section)
                for s in result.sources
            ],
            model=result.model,
            stop_reason=result.stop_reason,
            claude_mocked=writer_mocked,
        )
