"""Claude client interface and Phase 1 mock implementation."""

from __future__ import annotations

from abc import ABC, abstractmethod

from app.integrations.claude.schemas import (
    ClaudeContentBlock,
    ClaudeResponse,
    ClaudeUsage,
)


class ClaudeClient(ABC):
    """Abstract Claude client — live Anthropic wiring is Phase 3."""

    @abstractmethod
    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        """Generate an assistant message from system + user context."""


class MockClaudeClient(ClaudeClient):
    """Fixed deterministic response shaped like Anthropic Messages API.

    Never performs network I/O. Does not import HTTP clients.
    """

    MOCK_ID = "msg_mock_phase1"
    MOCK_MODEL = "claude-mock-phase1"
    MOCK_INPUT_TOKENS = 42
    MOCK_OUTPUT_TOKENS = 24

    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        _ = system_prompt  # accepted for interface parity with live client
        text = f"Phase 1 mock response from {department} agent for query: {user_message}."
        return ClaudeResponse(
            id=self.MOCK_ID,
            content=[ClaudeContentBlock(type="text", text=text)],
            model=self.MOCK_MODEL,
            stop_reason="end_turn",
            usage=ClaudeUsage(
                input_tokens=self.MOCK_INPUT_TOKENS,
                output_tokens=self.MOCK_OUTPUT_TOKENS,
            ),
        )


class LiveClaudeClient(ClaudeClient):
    """Placeholder for Phase 3 live Anthropic client."""

    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        # TODO(Phase 3): implement live Anthropic client
        raise NotImplementedError(
            "Live Claude client is not implemented in Phase 1. "
            "Set CLAUDE_CLIENT_MODE=mock or wait for Phase 3."
        )


def get_claude_client(mode: str) -> ClaudeClient:
    if mode == "mock":
        return MockClaudeClient()
    if mode == "live":
        return LiveClaudeClient()
    raise ValueError(f"Unknown CLAUDE_CLIENT_MODE: {mode}")
