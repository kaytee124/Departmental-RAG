"""Pydantic request/response models for /agents/*/query."""

from pydantic import BaseModel, ConfigDict, Field


class Citation(BaseModel):
    """Citation placeholder — always empty list in Phase 1; stable for frontend."""

    source: str | None = None
    snippet: str | None = None


class AgentQueryRequest(BaseModel):
    query: str = Field(..., min_length=1, description="User question for the department agent")

    model_config = ConfigDict(
        json_schema_extra={
            "examples": [{"query": "What cashout mismatches do we usually see on GHIPSS?"}]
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
