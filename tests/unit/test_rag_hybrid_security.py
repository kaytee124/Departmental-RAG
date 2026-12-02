"""Unit tests for Phase 4 RAG core, hybrid fusion, and department security."""

from pathlib import Path

from app.integrations.claude.client import MockClaudeClient
from app.rag.authz.filters import RetrievalAuthContext, chunk_is_visible
from app.rag.ingestion.chunker import chunk_text
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever, rrf_fuse
from app.rag.schemas import RetrievedChunk
from app.rag.service import RAGService
from app.rag.store import InMemoryVectorStore


def test_chunk_text_splits_paragraphs() -> None:
    text = "Para one.\n\n" + ("word " * 80) + "\n\nPara three."
    chunks = chunk_text(text, chunk_size=120, overlap=20)
    assert len(chunks) >= 2
    assert all(c.strip() for c in chunks)


def test_rrf_fuse_orders_shared_hits_higher() -> None:
    a = RetrievedChunk("1", "d", "hr", "a.md", "leave days", 0.9)
    b = RetrievedChunk("2", "d", "hr", "b.md", "other", 0.8)
    c = RetrievedChunk("1", "d", "hr", "a.md", "leave days", 0.7)
    fused = rrf_fuse([a, b], [c])
    assert fused[0].chunk_id == "1"


def test_department_isolation_filter() -> None:
    auth = RetrievalAuthContext(
        user_id=1,
        department_id="hr",
        permissions=("hr.read",),
        role_name="User",
    )
    assert chunk_is_visible("hr", "department", (), auth) is True
    assert chunk_is_visible("compliance", "department", (), auth) is False
    assert chunk_is_visible("compliance", "public", (), auth) is True
    assert chunk_is_visible("hr", "restricted", ("Manager",), auth) is False
    manager = RetrievalAuthContext(1, "hr", ("hr.read",), "Manager")
    assert chunk_is_visible("hr", "restricted", ("Manager",), manager) is True


def test_hybrid_retrieve_and_answer_with_citations(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr", "compliance"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.",
        encoding="utf-8",
    )
    (root / "compliance" / "Knowledge" / "gifts.md").write_text(
        "Gifts above GHS 200 require compliance pre-approval.",
        encoding="utf-8",
    )

    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)
    indexer.index_department(root, "hr")
    indexer.index_department(root, "compliance")

    retriever = HybridRetriever(store, embedder, dense_top_k=5, sparse_top_k=5, rerank_top_k=3)
    rag = RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=MockClaudeClient(),
        documents_root=root,
        indexer=indexer,
        min_relevance_score=0.05,
    )

    hr_answer = rag.answer(
        user_id=1,
        department_id="hr",
        query="How many days of annual leave?",
        permissions=["hr.read"],
        role_name="User",
    )
    assert hr_answer.sources
    assert all(s.source == "leave.md" for s in hr_answer.sources)
    assert "hr" in hr_answer.answer

    # HR user context must not surface compliance department chunks
    hr_auth_chunks = retriever.retrieve(
        "gifts pre-approval",
        RetrievalAuthContext(1, "hr", ("hr.read",), "User"),
    ).chunks
    assert all(c.department_id == "hr" or c.access_level == "public" for c in hr_auth_chunks)
    assert not any(c.department_id == "compliance" for c in hr_auth_chunks)

    compliance_answer = rag.answer(
        user_id=2,
        department_id="compliance",
        query="gift approval threshold",
        permissions=["compliance.read"],
    )
    assert compliance_answer.sources
    assert compliance_answer.sources[0].source == "gifts.md"
