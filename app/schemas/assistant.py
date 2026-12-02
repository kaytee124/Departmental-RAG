"""Request/response models for `/assistant/*` (server-side conversations + retry)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TOP_K = 50
MAX_SAMPLE_PER_TYPE = 25
TITLE_MAX = 48


def title_from(text: str) -> str:
    """Conversation title from the first question (same 48-char rule the portal used)."""
    collapsed = " ".join((text or "").split())
    if len(collapsed) > TITLE_MAX:
        return f"{collapsed[: TITLE_MAX - 3]}…"
    return collapsed or "New conversation"


class ConversationContext(BaseModel):
    """What the conversation is about. Omit for a general department question."""

    type: Literal["run", "doc"] = Field(
        description="`run`: a completed reconciliation run (RA only). `doc`: one Knowledge file."
    )
    run_id: int | None = Field(default=None, description="Required when `type` is `run`.")
    run_date: date | None = Field(
        default=None, description="Optional; filled from the run when omitted."
    )
    name: str | None = Field(
        default=None,
        description="Knowledge filename (as listed by the Knowledge library) when `type` is `doc`.",
    )
    title: str | None = Field(
        default=None, description="Display title of the document (defaults to `name`)."
    )

    @model_validator(mode="after")
    def _check_required(self) -> ConversationContext:
        if self.type == "run" and self.run_id is None:
            raise ValueError("run context requires run_id")
        if self.type == "doc" and not self.name:
            raise ValueError("doc context requires name")
        return self

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"type": "run", "run_id": 42},
                {"type": "doc", "name": "leave_policy.md", "title": "Leave policy"},
            ]
        }
    )


class ConversationCreate(BaseModel):
    context: ConversationContext | None = Field(
        default=None,
        description="Run or document the chat is about; omit for a general question.",
    )
    title: str | None = Field(
        default=None,
        max_length=160,
        description="Optional title. Defaults from the context, then from the first question.",
    )

    model_config = ConfigDict(
        json_schema_extra={"examples": [{}, {"context": {"type": "run", "run_id": 42}}]}
    )


class ConversationUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=160)
    clear_context: bool = Field(
        default=False,
        description="Detach the run/document so later questions are general department questions.",
    )


class MessageOut(BaseModel):
    id: int
    conversation_id: int
    role: Literal["user", "assistant"]
    content: str = Field(description="Question text, or the assistant's answer (empty on failure).")
    status: Literal["completed", "failed"] = Field(
        description="`failed` assistant replies carry `error`; retry them with "
        "`POST /assistant/conversations/{id}/messages/{user_message_id}/retry`."
    )
    error: str | None = None
    reply_to_id: int | None = Field(
        default=None, description="For assistant replies: id of the user message answered."
    )
    request: dict[str, Any] | None = Field(
        default=None, description="For user messages: query/top_k/sample_per_type/mode as sent."
    )
    response: dict[str, Any] | None = Field(
        default=None,
        description=(
            "For completed assistant replies: `citations`, `model`, `stop_reason`, "
            "`claude_mocked`, `output_kind`, `artifact`, `answer_kind`, and for run "
            "conversations `run_id`, `flag_types`, `policy_hits`."
        ),
    )
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ConversationOut(BaseModel):
    id: int
    title: str
    department: str | None
    context: ConversationContext | None = None
    message_count: int = 0
    last_message: MessageOut | None = Field(
        default=None, description="Most recent message (preview for lists)."
    )
    created_at: datetime
    updated_at: datetime


class ConversationDetailOut(ConversationOut):
    messages: list[MessageOut] = Field(default_factory=list, description="Oldest first.")


class MessageCreate(BaseModel):
    query: str | None = Field(
        default=None,
        min_length=1,
        description="The question. Required for `mode: ask`; ignored for `mode: explain`.",
        examples=["Why are there transactions missing in Interpay?"],
    )
    mode: Literal["ask", "explain"] = Field(
        default="ask",
        description=(
            "`ask` (default): answer `query` from the department's documents / the run. "
            "`explain` (run conversations only): the full Layer 2 investigation write-up "
            "of every flag in the run, no `query` needed."
        ),
    )
    top_k: int = Field(default=8, ge=1, le=MAX_TOP_K, description="Passages to retrieve.")
    llm: Literal["ollama", "claude"] = Field(
        default="ollama",
        description=(
            "Answer writer after retrieval. `ollama` (default) is local; "
            "`claude` uses the configured Claude client."
        ),
    )
    sample_per_type: int = Field(
        default=5,
        ge=1,
        le=MAX_SAMPLE_PER_TYPE,
        description="Run conversations: flag rows per type given to the model.",
    )
    output_kind: Literal["text", "pdf", "docx"] = Field(
        default="text",
        description=(
            "Narrative format for `mode: explain`. For `ask` the format is inferred from the "
            'question wording ("as a PDF report").'
        ),
    )

    @model_validator(mode="after")
    def _query_required_for_ask(self) -> MessageCreate:
        if self.mode == "ask" and not (self.query or "").strip():
            raise ValueError("query is required when mode is 'ask'")
        return self

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {"query": "How many annual leave days do employees get?"},
                {"query": "Which transactions showed up as duplicated?"},
                {"mode": "explain", "output_kind": "pdf"},
            ]
        }
    )


class MessageExchangeOut(BaseModel):
    """What `POST .../messages` and `POST .../messages/{id}/retry` return."""

    conversation: ConversationOut
    user_message: MessageOut
    assistant_message: MessageOut = Field(
        description=(
            "`status: completed` with the answer in `content`, or `status: failed` with "
            "`error` (HTTP is still 200 so the client can offer Retry)."
        )
    )
