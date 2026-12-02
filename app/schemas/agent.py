"""Pydantic request/response models for /agents/*/query and Knowledge Ask."""

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SerializerFunctionWrapHandler, model_serializer


class Citation(BaseModel):
    """Source passage reference returned with grounded answers.

    ``page`` and ``section`` are present only when the passage has them (paged
    documents such as PDFs, documents with headings). They are left out of the
    JSON otherwise, so citations of plain Markdown files look as they always did.
    """

    source: str | None = None
    snippet: str | None = None
    page: int | None = Field(default=None, description="1-based page number in the document.")
    section: str | None = Field(
        default=None, description='Heading path of the passage, e.g. "4. Finance > 4.2 Tax".'
    )

    @model_serializer(mode="wrap")
    def _omit_missing_location(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for key in ("page", "section"):
            if data.get(key) is None:
                data.pop(key, None)
        return data


class AskArtifactOut(BaseModel):
    """Narrative PDF/DOCX produced by Ask when the prompt asked for a report."""

    filename: str
    content_type: str
    s3_path: str
    download_url: str = Field(
        description="GET this path (with the same bearer token) to download the file."
    )


class AgentQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, description="User question for the department agent")
    llm: Literal["ollama", "claude"] = Field(
        default="ollama",
        description=(
            "Which model writes the answer after retrieval. "
            "`ollama` is local (default); `claude` uses the configured Claude client."
        ),
    )
    top_k: int = Field(
        default=8,
        ge=1,
        le=50,
        description="Passages to retrieve before synthesis.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "query": "What cashout mismatches do we usually see on GHIPSS?",
                    "llm": "ollama",
                    "top_k": 8,
                }
            ]
        }
    )


class AgentQueryResponse(BaseModel):
    department: str
    query: str
    response: str
    citations: list[Citation] = Field(default_factory=list)
    model: str
    stop_reason: str | None = None
    claude_mocked: bool = True
    output_kind: Literal["text", "pdf", "docx"] = Field(
        default="text",
        description=(
            "Inferred from the prompt wording: `text` (default) or `pdf` / `docx` "
            "when the user asked for a report or document."
        ),
    )
    artifact: AskArtifactOut | None = Field(
        default=None,
        description="Present only when `output_kind` is `pdf` or `docx`.",
    )

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "department": "revenue_assurance",
                    "query": "What cashout mismatches do we usually see on GHIPSS?",
                    "response": (
                        "Phase 1 mock response from revenue_assurance agent for query: "
                        "What cashout mismatches do we usually see on GHIPSS?."
                    ),
                    "citations": [],
                    "model": "claude-mock-phase1",
                    "stop_reason": "end_turn",
                    "claude_mocked": True,
                }
            ]
        }
    )
