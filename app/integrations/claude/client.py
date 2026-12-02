"""Claude client interface, deterministic mock, and lazy live factory."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections import deque

from app.integrations.claude.schemas import (
    ClaudeContentBlock,
    ClaudeResponse,
    ClaudeUsage,
)
from app.integrations.llm.tools import (
    AssistantTurn,
    ChatMessage,
    ToolSpec,
)


class ClaudeClient(ABC):
    """Abstract Claude client — mock (default) or live Anthropic (Phase 5)."""

    @abstractmethod
    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        """Generate an assistant message from system + user context."""

    def generate_with_tools(
        self,
        system_prompt: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        *,
        department: str,
    ) -> AssistantTurn:
        """Optional tool-calling turn. Default: collapse to plain generate()."""
        _ = tools
        user_bits = [m.content for m in messages if m.role in ("user", "tool") and m.content]
        user_message = "\n\n".join(user_bits) or "(empty)"
        response = self.generate(system_prompt, user_message, department=department)
        return AssistantTurn(
            text=response.text(),
            tool_calls=[],
            model=response.model,
            stop_reason=response.stop_reason,
        )


class MockClaudeClient(ClaudeClient):
    """Fixed deterministic response shaped like Anthropic Messages API.

    Never performs network I/O. Does not import HTTP clients.
    Optional ``scripted_turns`` queue drives ``generate_with_tools`` in tests.
    """

    MOCK_ID = "msg_mock_phase1"
    MOCK_MODEL = "claude-mock-phase1"
    MOCK_INPUT_TOKENS = 42
    MOCK_OUTPUT_TOKENS = 24

    def __init__(self, scripted_turns: list[AssistantTurn] | None = None) -> None:
        self._scripted: deque[AssistantTurn] = deque(scripted_turns or [])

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

    def generate_with_tools(
        self,
        system_prompt: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        *,
        department: str,
    ) -> AssistantTurn:
        if self._scripted:
            return self._scripted.popleft()
        # Default: one-shot text that mentions tools were available.
        _ = (system_prompt, tools)
        last_user = next(
            (m.content for m in reversed(messages) if m.role == "user" and m.content),
            "",
        )
        return AssistantTurn(
            text=(
                f"Phase 1 mock tool-capable response from {department} " f"for query: {last_user}."
            ),
            tool_calls=[],
            model=self.MOCK_MODEL,
            stop_reason="end_turn",
        )


def get_claude_client(
    mode: str,
    *,
    api_key: str | None = None,
    model: str | None = None,
    max_tokens: int | None = None,
) -> ClaudeClient:
    """Factory. ``live`` lazily loads the Anthropic-backed client (Phase 5)."""
    if mode == "mock":
        return MockClaudeClient()
    if mode == "live":
        from app.core.config import get_settings
        from app.integrations.claude.live import LiveClaudeClient

        settings = get_settings()
        return LiveClaudeClient(
            api_key=api_key if api_key is not None else settings.anthropic_api_key,
            model=model or settings.claude_model,
            max_tokens=max_tokens or settings.claude_max_tokens,
        )
    raise ValueError(f"Unknown CLAUDE_CLIENT_MODE: {mode}")
