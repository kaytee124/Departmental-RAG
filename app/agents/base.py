"""Abstract Department Agent interface (PRD §6.1)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.integrations.claude.client import ClaudeClient
from app.schemas.agent import AgentQueryResponse


class Agent(ABC):
    """Shared agent contract — Phase 4/7 real agents implement without router changes."""

    name: str
    system_prompt: str

    def __init__(self, claude_client: ClaudeClient) -> None:
        self._claude = claude_client

    @abstractmethod
    def department_key(self) -> str:
        """Stable department path key (e.g. finance)."""

    def handle(self, query: str, *, claude_mocked: bool = True) -> AgentQueryResponse:
        """Assemble minimal context, call Claude, wrap in API response schema."""
        claude_response = self._claude.generate(
            self.system_prompt,
            query,
            department=self.department_key(),
        )
        return AgentQueryResponse(
            department=self.department_key(),
            query=query,
            response=claude_response.text(),
            citations=[],
            model=claude_response.model,
            stop_reason=claude_response.stop_reason,
            claude_mocked=claude_mocked,
        )
