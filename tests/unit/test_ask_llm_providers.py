"""Ask Mode: Ollama vs Claude writers after the same retrieval."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from app.api.v1.knowledge import KnowledgeAskRequest
from app.integrations.claude.client import MockClaudeClient
from app.integrations.llm.ollama import OllamaClient, OllamaError
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.schemas import SearchHit
from app.rag.service import RAGService, _format_hits
from app.rag.store import InMemoryVectorStore
from app.schemas.agent import AgentQueryRequest
from app.schemas.assistant import MessageCreate
from pydantic import ValidationError


def _fake_ollama_transport(text: str = "Aligned with Clear/Purge policy.") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/api/chat")
        body = json.loads(request.content.decode())
        assert body["model"] == "qwen2.5:7b"
        assert body["stream"] is False
        assert body["messages"][0]["role"] == "system"
        return httpx.Response(
            200,
            json={
                "model": "qwen2.5:7b",
                "message": {"role": "assistant", "content": text},
                "done": True,
                "prompt_eval_count": 12,
                "eval_count": 8,
            },
        )

    return httpx.MockTransport(handler)


def _build(
    root: Path,
    *,
    ollama: OllamaClient | None,
    ask_default: str = "ollama",
) -> RAGService:
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    return RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder, dense_top_k=5, sparse_top_k=5, rerank_top_k=4),
        claude=MockClaudeClient(),
        ollama=ollama,
        ask_llm_default=ask_default,  # type: ignore[arg-type]
        documents_root=root,
        indexer=KnowledgeIndexer(store, embedder, chunk_size=400, chunk_overlap=40),
        min_relevance_score=0.05,
    )


def test_format_hits_labels_source_page_and_section() -> None:
    text = _format_hits(
        [
            SearchHit(
                document_id="d",
                chunk_id="c",
                filename="policy.md",
                content="body",
                score=1.0,
                department_id="hr",
                page=3,
                section="2.1 Leave",
            )
        ]
    )
    assert 'Source: policy.md, p. 3, section "2.1 Leave"' in text
    assert "body" in text


def test_ask_defaults_to_ollama_and_returns_sources(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "media_policy.md").write_text(
        "# 4.6 Sanitization\n\nGovern requires accountability for media sanitization decisions.\n",
        encoding="utf-8",
    )
    ollama = OllamaClient(
        model="qwen2.5:7b",
        transport=_fake_ollama_transport("Govern maps to RA reconciliation ownership."),
    )
    rag = _build(root, ollama=ollama, ask_default="ollama")
    rag.index_department("hr")

    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="accountability for media sanitization",
        permissions=["hr.read"],
        top_k=4,
    )
    assert "Govern maps to RA reconciliation ownership." in answer.answer
    assert answer.model == "ollama:qwen2.5:7b"
    assert answer.sources
    assert answer.sources[0].source == "media_policy.md"


def test_ask_llm_claude_uses_mock_client(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.",
        encoding="utf-8",
    )
    rag = _build(root, ollama=None, ask_default="ollama")
    rag.index_department("hr")
    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="annual leave days",
        permissions=["hr.read"],
        llm="claude",
    )
    assert answer.model == "claude-mock-phase1"
    assert "hr" in answer.answer


def test_ollama_unreachable_raises_clear_error() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    client = OllamaClient(model="qwen2.5:7b", transport=httpx.MockTransport(boom))
    with pytest.raises(OllamaError, match="not reachable"):
        client.generate("sys", "user", department="hr")


def test_request_schemas_default_llm_ollama() -> None:
    ask = KnowledgeAskRequest(query="What is Clear for magnetic disks?")
    assert ask.llm == "ollama"
    assert ask.top_k == 8
    msg = MessageCreate(query="What is Clear for magnetic disks?")
    assert msg.llm == "ollama"
    assert msg.top_k == 8
    agent = AgentQueryRequest(query="What is Clear for magnetic disks?")
    assert agent.llm == "ollama"
    assert agent.top_k == 8
    with pytest.raises(ValidationError):
        KnowledgeAskRequest(query="x", llm="gpt")  # type: ignore[arg-type]
