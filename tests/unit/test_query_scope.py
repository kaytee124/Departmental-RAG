"""Unit tests for department query-scope guards."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.integrations.claude.client import MockClaudeClient
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.scope import OutOfScopeQueryError, validate_query_scope
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore


def test_blocks_general_offtopic_for_hr() -> None:
    with pytest.raises(OutOfScopeQueryError) as exc:
        validate_query_scope("hr", "what time is it in ohio")
    assert exc.value.reason == "general_knowledge"


def test_blocks_cross_department_bd_from_hr() -> None:
    with pytest.raises(OutOfScopeQueryError) as exc:
        validate_query_scope("hr", "what products is bd working on")
    assert exc.value.reason == "cross_department"
    assert "HR" in exc.value.message


def test_allows_hr_leave_query() -> None:
    validate_query_scope("hr", "How many annual leave days do employees get?")


def test_ask_returns_out_of_scope_without_llm(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave.",
        encoding="utf-8",
    )
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder)
    indexer.index_department(root, "hr")
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder),
        claude=MockClaudeClient(),
        documents_root=root,
        indexer=indexer,
        min_relevance_score=0.05,
    )
    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="what products is bd working on",
        permissions=["hr.read"],
    )
    assert answer.stop_reason == "out_of_scope"
    assert "HR" in answer.answer
    assert answer.sources == []


def test_search_raises_for_offtopic(tmp_path: Path) -> None:
    root = tmp_path / "docs"
    ensure_knowledge_tree(root, {"hr"})
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder),
        claude=MockClaudeClient(),
        documents_root=root,
        min_relevance_score=0.05,
    )
    with pytest.raises(OutOfScopeQueryError):
        rag.search(
            user_id=1,
            department_id="hr",
            query="what time is it in ohio",
            permissions=["hr.read"],
        )
