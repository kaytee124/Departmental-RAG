"""Live Anthropic Messages API client (Phase 5).

Imported lazily by ``get_claude_client("live")`` so the mock path never loads
the Anthropic SDK or any HTTP client.
"""

from __future__ import annotations

from app.integrations.claude.client import ClaudeClient
from app.integrations.claude.schemas import (
    ClaudeContentBlock,
    ClaudeResponse,
    ClaudeUsage,
)
from app.integrations.llm.tools import (
    AssistantTurn,
    ChatMessage,
    ToolCall,
    ToolSpec,
)


class LiveClaudeConfigError(RuntimeError):
    """Raised when live mode is requested without the required configuration."""


class LiveClaudeClient(ClaudeClient):
    """Anthropic Messages API wrapper returning the platform's ClaudeResponse shape."""

    def __init__(
        self,
        *,
        api_key: str | None,
        model: str,
        max_tokens: int = 1024,
        timeout_seconds: float = 60.0,
    ) -> None:
        if not api_key or not api_key.strip():
            raise LiveClaudeConfigError(
                "CLAUDE_CLIENT_MODE=live requires ANTHROPIC_API_KEY to be set."
            )
        self.model = model
        self.max_tokens = max_tokens
        self._timeout = timeout_seconds
        self._api_key = api_key.strip()
        self._client = None

    def _sdk(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover - dependency guard
                raise LiveClaudeConfigError(
                    "The 'anthropic' package is required for CLAUDE_CLIENT_MODE=live."
                ) from exc
            self._client = anthropic.Anthropic(api_key=self._api_key, timeout=self._timeout)
        return self._client

    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        _ = department  # department is encoded in the system prompt by callers
        message = self._sdk().messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system_prompt,
            messages=[{"role": "user", "content": user_message}],
        )
        blocks = [
            ClaudeContentBlock(type="text", text=getattr(block, "text", ""))
            for block in message.content
            if getattr(block, "type", None) == "text"
        ]
        usage = getattr(message, "usage", None)
        return ClaudeResponse(
            id=message.id,
            content=blocks or [ClaudeContentBlock(type="text", text="")],
            model=message.model,
            stop_reason=getattr(message, "stop_reason", None),
            stop_sequence=getattr(message, "stop_sequence", None),
            usage=ClaudeUsage(
                input_tokens=getattr(usage, "input_tokens", 0) if usage else 0,
                output_tokens=getattr(usage, "output_tokens", 0) if usage else 0,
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
        _ = department
        anthropic_tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "input_schema": tool.input_schema,
            }
            for tool in tools
        ]
        wire_messages: list[dict] = []
        for message in messages:
            if message.role == "tool":
                wire_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": message.tool_call_id or "",
                                "content": message.content,
                            }
                        ],
                    }
                )
                continue
            if message.role == "assistant" and message.tool_calls:
                content: list[dict] = []
                if message.content:
                    content.append({"type": "text", "text": message.content})
                for call in message.tool_calls:
                    content.append(
                        {
                            "type": "tool_use",
                            "id": call.id,
                            "name": call.name,
                            "input": call.input,
                        }
                    )
                wire_messages.append({"role": "assistant", "content": content})
                continue
            if message.role in ("user", "assistant") and message.content:
                wire_messages.append({"role": message.role, "content": message.content})

        response = self._sdk().messages.create(
            model=self.model,
            max_tokens=self.max_tokens,
            system=system_prompt,
            messages=wire_messages or [{"role": "user", "content": "(empty)"}],
            tools=anthropic_tools,
        )
        text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in response.content:
            block_type = getattr(block, "type", None)
            if block_type == "text":
                text_parts.append(getattr(block, "text", "") or "")
            elif block_type == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=getattr(block, "id", ""),
                        name=getattr(block, "name", ""),
                        input=dict(getattr(block, "input", None) or {}),
                    )
                )
        return AssistantTurn(
            text="".join(text_parts).strip(),
            tool_calls=tool_calls,
            model=response.model,
            stop_reason=getattr(response, "stop_reason", None),
        )
