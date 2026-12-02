"""RAG DTOs."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ChunkRecord:
    chunk_id: str
    document_id: str
    department_id: str
    filename: str
    text: str
    access_level: str = "department"
    allowed_roles: tuple[str, ...] = ()
    version: int = 1
    page: int | None = None
    section: str | None = None


@dataclass
class RetrievedChunk:
    chunk_id: str
    document_id: str
    department_id: str
    filename: str
    text: str
    score: float
    access_level: str = "department"
    page: int | None = None
    section: str | None = None


@dataclass
class SearchHit:
    """Search Mode result — provenance without LLM generation."""

    document_id: str
    chunk_id: str
    filename: str
    content: str
    score: float
    department_id: str
    page: int | None = None
    section: str | None = None


@dataclass
class SearchResult:
    query: str
    results: list[SearchHit] = field(default_factory=list)


@dataclass
class SourceRef:
    source: str
    snippet: str
    page: int | None = None  # 1-based page for paged documents (PDF)
    section: str | None = None  # heading path, e.g. "4. Finance > 4.2 Tax rules"


@dataclass
class RAGAnswer:
    answer: str
    sources: list[SourceRef] = field(default_factory=list)
    model: str = "claude-mock-phase1"
    stop_reason: str | None = "end_turn"
    confidence: float | None = None
