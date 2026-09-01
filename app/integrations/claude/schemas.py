"""Request/response models mirroring the Anthropic Messages API shape."""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ClaudeContentBlock(BaseModel):
    type: Literal["text"] = "text"
    text: str


class ClaudeUsage(BaseModel):
    input_tokens: int
    output_tokens: int


class ClaudeResponse(BaseModel):
    """Subset of Anthropic Messages API Message object used by this platform."""

    id: str
    type: Literal["message"] = "message"
    role: Literal["assistant"] = "assistant"
    content: list[ClaudeContentBlock]
    model: str
    stop_reason: str | None = None
    stop_sequence: str | None = None
    usage: ClaudeUsage

    def text(self) -> str:
        return "".join(block.text for block in self.content if block.type == "text")

    def model_dump_anthropic(self) -> dict[str, Any]:
        return self.model_dump()


class ClaudeGenerateRequest(BaseModel):
    """Internal generate() input — not an Anthropic wire payload."""

    system_prompt: str
    user_message: str
    department: str = Field(description="Department key for deterministic mock text")
