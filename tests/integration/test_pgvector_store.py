"""Integration: Postgres pgvector store (skips if DB/pgvector unavailable)."""

from __future__ import annotations

from pathlib import Path

import pytest
from app.db.session import SessionLocal
from app.rag.authz.filters import RetrievalAuthContext
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.store import PostgresVectorStore
from sqlalchemy import text


@pytest.fixture
def pgvector_ready(db) -> None:
    try:
        db.execute(text("SELECT 1 FROM rag_chunks LIMIT 0"))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        pytest.skip(f"rag_chunks / pgvector not available: {exc!r}")


def test_postgres_index_and_dense_search(db, pgvector_ready, tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year.",
        encoding="utf-8",
    )

    store = PostgresVectorStore(SessionLocal)
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)
    # Indexer reuses `db` for registry + chunks, then commits.
    stats = indexer.index_department(root, "hr", db=db)
    assert stats["indexed"] >= 1
    assert stats["chunks"] >= 1

    auth = RetrievalAuthContext(1, "hr", ("hr.read",), "User")
    dense = store.dense_search(embedder.embed("annual leave days"), limit=5, auth=auth)
    assert dense
    assert dense[0].filename == "leave.md"
    assert dense[0].department_id == "hr"

    sparse = store.sparse_search("annual leave", limit=5, auth=auth)
    assert sparse
    assert sparse[0].filename == "leave.md"

    other = RetrievalAuthContext(2, "compliance", ("compliance.read",), "User")
    leaked = store.dense_search(embedder.embed("annual leave days"), limit=5, auth=other)
    assert not any(c.department_id == "hr" and c.access_level != "public" for c in leaked)

    db.execute(text("DELETE FROM rag_chunks WHERE department_id = 'hr' AND filename = 'leave.md'"))
    db.execute(
        text("DELETE FROM rag_documents WHERE department_id = 'hr' AND relative_path LIKE :pat"),
        {"pat": "%leave.md"},
    )
    db.commit()
