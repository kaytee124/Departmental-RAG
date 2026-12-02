"""Unit tests for embedding providers and Search Mode (no LLM)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from app.core.config import Settings
from app.integrations.claude.client import MockClaudeClient
from app.rag.ingestion import embedder as embedder_mod
from app.rag.ingestion.embedder import (
    HashEmbedder,
    LocalSentenceTransformerProvider,
    get_embedding_provider,
)
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore


def test_factory_selects_hash() -> None:
    settings = Settings(rag_embedder_mode="hash", rag_embedding_dims=32)
    provider = get_embedding_provider(settings)
    assert isinstance(provider, HashEmbedder)
    assert provider.dims == 32
    vec = provider.embed("leave policy")
    assert len(vec) == 32


def test_factory_rejects_unknown_mode() -> None:
    settings = Settings(rag_embedder_mode="hash")
    object.__setattr__(settings, "rag_embedder_mode", "openai")  # type: ignore[misc]
    with pytest.raises(ValueError, match="Unsupported RAG_EMBEDDER_MODE"):
        get_embedding_provider(settings)


def test_local_sentence_transformer_provider_mocked(monkeypatch: pytest.MonkeyPatch) -> None:
    class _FakeModel:
        def get_sentence_embedding_dimension(self) -> int:
            return 384

        def encode(self, texts: list[str], **_kwargs: object):
            import numpy as np

            return np.asarray([[0.1] * 384 for _ in texts], dtype=float)

    fake_st = MagicMock()
    fake_st.SentenceTransformer = lambda _name, **_kwargs: _FakeModel()
    monkeypatch.setitem(__import__("sys").modules, "sentence_transformers", fake_st)

    provider = LocalSentenceTransformerProvider(model_name="fake-mini")
    assert provider.dims == 384
    assert len(provider.embed("refund policy")) == 384
    assert len(provider.embed_many(["a", "b"])) == 2

    settings = Settings(
        rag_embedder_mode="sentence_transformers",
        rag_st_model="fake-mini",
    )
    built = get_embedding_provider(settings)
    assert built.dims == 384
    _ = embedder_mod  # module under test


def test_search_mode_never_calls_claude(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.",
        encoding="utf-8",
    )
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)
    indexer.index_department(root, "hr")
    retriever = HybridRetriever(store, embedder, dense_top_k=5, sparse_top_k=5, rerank_top_k=3)

    claude = MagicMock(spec=MockClaudeClient)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=claude,
        documents_root=root,
        indexer=indexer,
        min_relevance_score=0.05,
    )
    found = rag.search(
        user_id=1,
        department_id="hr",
        query="annual leave days",
        permissions=["hr.read"],
        top_k=3,
    )
    assert found.query == "annual leave days"
    assert found.results
    assert found.results[0].filename == "leave.md"
    assert found.results[0].content
    claude.generate.assert_not_called()


def test_ask_mode_refuses_without_context(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    retriever = HybridRetriever(store, embedder)
    claude = MagicMock(spec=MockClaudeClient)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=claude,
        documents_root=root,
        min_relevance_score=0.05,
    )
    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="unknown topic xyz",
        permissions=["hr.read"],
    )
    assert "couldn't find enough information" in answer.answer.lower()
    assert answer.sources == []
    claude.generate.assert_not_called()


def test_filter_relevant_reuses_passed_query_embedding() -> None:
    """Relevance filter must not re-embed the query when retrieve already did."""

    class RecordingEmbedder:
        def __init__(self) -> None:
            self.embed_calls: list[str] = []
            self.embed_many_calls: list[list[str]] = []

        @property
        def dims(self) -> int:
            return 2

        def embed(self, text: str) -> list[float]:
            self.embed_calls.append(text)
            return [1.0, 0.0]

        def embed_many(self, texts: list[str]) -> list[list[float]]:
            self.embed_many_calls.append(list(texts))
            return [[1.0, 0.0] for _ in texts]

    from app.rag.schemas import SearchHit

    embedder = RecordingEmbedder()
    rag = RAGService(
        store=InMemoryVectorStore(),
        embedder=embedder,
        retriever=HybridRetriever(InMemoryVectorStore(), embedder),
        claude=MagicMock(spec=MockClaudeClient),
        documents_root=Path("."),
        min_relevance_score=0.05,
    )
    hits = [
        SearchHit(
            document_id="d1",
            chunk_id="c1",
            filename="policy.md",
            content="annual leave days",
            score=0.9,
            department_id="hr",
        )
    ]
    kept = rag._filter_relevant("annual leave", hits, query_embedding=[1.0, 0.0])
    assert kept
    assert embedder.embed_calls == []
    assert embedder.embed_many_calls == [["annual leave days"]]
