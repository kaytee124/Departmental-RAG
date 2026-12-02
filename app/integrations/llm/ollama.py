"""Local Ollama chat client for Ask Mode (generation only; not embeddings)."""

from __future__ import annotations

import logging
import uuid
from typing import Any

import httpx

from app.integrations.claude.schemas import ClaudeContentBlock, ClaudeResponse, ClaudeUsage
from app.integrations.llm.tools import (
    AssistantTurn,
    ChatMessage,
    ToolCall,
    ToolSpec,
)

logger = logging.getLogger("app.integrations.ollama")


class OllamaError(RuntimeError):
    """Ollama is unreachable, the model is missing, or the reply was empty."""


class OllamaClient:
    """``POST /api/chat`` (non-stream). Same ``generate`` shape as ``ClaudeClient``."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:7b",
        timeout_seconds: float = 180.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    def generate(
        self,
        system_prompt: str,
        user_message: str,
        *,
        department: str,
    ) -> ClaudeResponse:
        _ = department
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
        }
        url = f"{self.base_url}/api/chat"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                response = client.post(url, json=payload)
        except httpx.HTTPError as exc:
            raise OllamaError(
                f"Ollama is not reachable at {self.base_url}. "
                "Start Ollama and ensure the Ask model is pulled "
                f"(`ollama pull {self.model}`)."
            ) from exc

        if response.status_code == 404:
            raise OllamaError(
                f"Ollama model {self.model!r} is not installed. " f"Run: ollama pull {self.model}"
            )
        if response.status_code >= 400:
            detail = (response.text or "").strip()[:300]
            raise OllamaError(
                f"Ollama returned HTTP {response.status_code} for model {self.model!r}: {detail}"
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise OllamaError("Ollama returned a non-JSON body.") from exc

        message = data.get("message") or {}
        text = (message.get("content") or "").strip()
        if not text:
            raise OllamaError(f"Ollama model {self.model!r} returned an empty answer.")

        eval_count = int(data.get("eval_count") or 0)
        prompt_eval = int(data.get("prompt_eval_count") or 0)
        return ClaudeResponse(
            id=f"ollama-{uuid.uuid4().hex[:12]}",
            content=[ClaudeContentBlock(type="text", text=text)],
            model=f"ollama:{self.model}",
            stop_reason="end_turn" if data.get("done", True) else "length",
            usage=ClaudeUsage(input_tokens=prompt_eval, output_tokens=eval_count),
        )

    def generate_with_tools(
        self,
        system_prompt: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec],
        *,
        department: str,
    ) -> AssistantTurn:
        """Ollama tool calling; falls back to plain generate if tools are rejected."""
        _ = department
        wire = [{"role": "system", "content": system_prompt}, *_ollama_messages(messages)]
        payload: dict[str, Any] = {
            "model": self.model,
            "stream": False,
            "messages": wire,
            "tools": _ollama_tools_payload(tools),
        }
        url = f"{self.base_url}/api/chat"
        try:
            with httpx.Client(timeout=self.timeout_seconds, transport=self._transport) as client:
                response = client.post(url, json=payload)
        except httpx.HTTPError:
            # Soft-fail to text-only generation.
            collapsed = "\n\n".join(
                m.content for m in messages if m.role in ("user", "tool") and m.content
            )
            plain = self.generate(system_prompt, collapsed or "(empty)", department=department)
            return AssistantTurn(
                text=plain.text(),
                tool_calls=[],
                model=plain.model,
                stop_reason=plain.stop_reason,
            )

        if response.status_code >= 400:
            collapsed = "\n\n".join(
                m.content for m in messages if m.role in ("user", "tool") and m.content
            )
            plain = self.generate(system_prompt, collapsed or "(empty)", department=department)
            return AssistantTurn(
                text=plain.text(),
                tool_calls=[],
                model=plain.model,
                stop_reason=plain.stop_reason,
            )

        try:
            data = response.json()
        except ValueError as exc:
            raise OllamaError("Ollama returned a non-JSON body.") from exc

        message = data.get("message") or {}
        text = (message.get("content") or "").strip()
        tool_calls: list[ToolCall] = []
        for idx, raw in enumerate(message.get("tool_calls") or []):
            function = raw.get("function") or {}
            name = str(function.get("name") or "")
            arguments = function.get("arguments") or {}
            if isinstance(arguments, str):
                try:
                    import json as _json

                    arguments = _json.loads(arguments)
                except ValueError:
                    arguments = {"raw": arguments}
            if not name:
                continue
            tool_calls.append(
                ToolCall(
                    id=str(raw.get("id") or f"ollama_tool_{idx}"),
                    name=name,
                    input=dict(arguments) if isinstance(arguments, dict) else {},
                )
            )
        return AssistantTurn(
            text=text,
            tool_calls=tool_calls,
            model=f"ollama:{self.model}",
            stop_reason="tool_calls"
            if tool_calls
            else ("end_turn" if data.get("done", True) else "length"),
        )


def get_ollama_client(
    *,
    base_url: str,
    model: str,
    timeout_seconds: float = 180.0,
) -> OllamaClient:
    return OllamaClient(base_url=base_url, model=model, timeout_seconds=timeout_seconds)


def _ollama_tools_payload(tools: list[ToolSpec]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            },
        }
        for tool in tools
    ]


def _ollama_messages(messages: list[ChatMessage]) -> list[dict[str, Any]]:
    wire: list[dict[str, Any]] = []
    for message in messages:
        if message.role == "tool":
            wire.append(
                {
                    "role": "tool",
                    "tool_name": message.name or "",
                    "content": message.content,
                }
            )
            continue
        if message.role == "assistant" and message.tool_calls:
            entry: dict[str, Any] = {"role": "assistant", "content": message.content or ""}
            entry["tool_calls"] = [
                {
                    "type": "function",
                    "function": {
                        "name": call.name,
                        "arguments": call.input,
                    },
                }
                for call in message.tool_calls
            ]
            wire.append(entry)
            continue
        if message.role in ("user", "assistant", "system") and message.content:
            wire.append({"role": message.role, "content": message.content})
    return wire
