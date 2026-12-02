"""Catalog Ask — inventory intent and title listing without passage RAG."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

from app.integrations.claude.client import MockClaudeClient
from app.rag.catalog import (
    CatalogDocument,
    format_catalog_answer,
    is_catalog_query,
    list_department_documents,
)
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore


def test_is_catalog_query_matches_starter_and_list_phrasing() -> None:
    assert is_catalog_query("What are the key policies I should know?")
    assert is_catalog_query("list my policies")
    assert is_catalog_query("What's in the knowledge library?")
    assert is_catalog_query("show our documents")


def test_is_catalog_query_rejects_narrow_policy_questions() -> None:
    assert not is_catalog_query("What is the duplicate control total threshold?")
    assert not is_catalog_query("How do we handle unmatched transactions?")
    assert not is_catalog_query("ben ten")


def test_list_department_documents_scans_knowledge_folder(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    knowledge = root / "hr" / "Knowledge"
    (knowledge / "leave_policy.md").write_text("Leave is 20 days.", encoding="utf-8")
    (knowledge / "remote_working.md").write_text("Remote OK.", encoding="utf-8")
    (knowledge / "notes.tmp").write_text("ignored", encoding="utf-8")

    docs = list_department_documents("hr", root, db=None)
    assert [d.filename for d in docs] == ["leave_policy.md", "remote_working.md"]
    assert docs[0].title == "leave policy"


def test_catalog_ask_returns_titles(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave_policy.md").write_text(
        "Employees receive 20 days of annual leave.",
        encoding="utf-8",
    )
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=32)
    claude = MockClaudeClient()
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder),
        claude=claude,
        documents_root=root,
        min_relevance_score=0.05,
    )
    rag._list_catalog_documents = lambda _dept: [  # type: ignore[method-assign]
        CatalogDocument(filename="leave_policy.md", title="leave policy")
    ]

    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="What are the key policies I should know?",
        permissions=["hr.read"],
        llm="claude",
    )
    assert answer.stop_reason == "catalog"
    assert answer.sources
    assert answer.sources[0].source == "leave_policy.md"
    assert "leave policy" in answer.answer.lower()
    assert "leave_policy.md" in answer.answer


def test_catalog_ask_empty_folder_is_no_context(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=32)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=HybridRetriever(store, embedder),
        claude=MagicMock(spec=MockClaudeClient),
        documents_root=root,
    )
    rag._list_catalog_documents = lambda _dept: []  # type: ignore[method-assign]

    answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="list my policies",
        permissions=["hr.read"],
    )
    assert answer.stop_reason == "no_context"
    assert "index_rag_knowledge" in answer.answer
    assert answer.sources == []


def test_format_catalog_answer_lists_titles() -> None:
    text = format_catalog_answer(
        "revenue_assurance",
        [CatalogDocument("dup.md", "duplicate control")],
    )
    assert "Revenue Assurance" in text
    assert "duplicate control" in text
    assert "`dup.md`" in text
