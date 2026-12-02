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


def _remove_test_document(db, filename: str = "leave.md") -> None:
    db.rollback()
    db.execute(
        text("DELETE FROM rag_chunks WHERE department_id = 'hr' AND filename = :name"),
        {"name": filename},
    )
    db.execute(
        text("DELETE FROM rag_documents WHERE department_id = 'hr' AND relative_path LIKE :pat"),
        {"pat": f"%{filename}"},
    )
    db.commit()


def test_postgres_index_and_dense_search(db, pgvector_ready, tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    # "zzpgvectorprobe" appears in no real document, so the sparse query below
    # matches this file only, whatever else the database holds for HR.
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of annual leave per year (ref zzpgvectorprobe).",
        encoding="utf-8",
    )

    store = PostgresVectorStore(SessionLocal)
    embedder = HashEmbedder(dims=384)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)
    # A failed earlier run must not leave a row that makes this one skip the file.
    _remove_test_document(db)
    try:
        # Indexer reuses `db` for registry + chunks, then commits.
        stats = indexer.index_department(root, "hr", db=db)
        assert stats["indexed"] >= 1
        assert stats["chunks"] >= 1

        auth = RetrievalAuthContext(1, "hr", ("hr.read",), "User")
        dense = store.dense_search(embedder.embed("annual leave days"), limit=5, auth=auth)
        assert dense
        assert dense[0].filename == "leave.md"
        assert dense[0].department_id == "hr"

        sparse = store.sparse_search("annual leave zzpgvectorprobe", limit=5, auth=auth)
        assert sparse
        assert sparse[0].filename == "leave.md"

        other = RetrievalAuthContext(2, "compliance", ("compliance.read",), "User")
        leaked = store.dense_search(embedder.embed("annual leave days"), limit=5, auth=other)
        assert not any(c.department_id == "hr" and c.access_level != "public" for c in leaked)
    finally:
        _remove_test_document(db)


def test_keyword_search_can_fall_back_to_some_of_the_words(
    db, pgvector_ready, tmp_path: Path
) -> None:
    """A question worded differently from the document has no chunk that holds all of its
    words. Without the fallback keyword search then finds nothing."""
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    # Words that no real document has, so only these two files can match.
    names = ("zzfallback_carry.md", "zzfallback_sick.md")
    (root / "hr" / "Knowledge" / names[0]).write_text(
        "Up to ten days may be carried over into the next year (ref zzfallbackprobe).",
        encoding="utf-8",
    )
    (root / "hr" / "Knowledge" / names[1]).write_text(
        "A doctor's note is needed after three days (ref zzfallbackprobe zzsicknote).",
        encoding="utf-8",
    )
    strict = PostgresVectorStore(SessionLocal)
    relaxed = PostgresVectorStore(SessionLocal, sparse_fallback=True)
    indexer = KnowledgeIndexer(strict, HashEmbedder(dims=384), chunk_size=200, chunk_overlap=20)
    for name in names:
        _remove_test_document(db, name)
    try:
        assert indexer.index_department(root, "hr", db=db)["indexed"] >= 2
        auth = RetrievalAuthContext(1, "hr", ("hr.read",), "User")

        # One of the three words is in no chunk at all.
        question = "zzfallbackprobe zzsicknote zzabsentword"
        assert strict.sparse_search(question, limit=5, auth=auth) == []
        found = relaxed.sparse_search(question, limit=5, auth=auth)
        assert [chunk.filename for chunk in found] == [names[1], names[0]]  # two words, then one
        assert all(chunk.score > 0 for chunk in found)

        # A chunk with every word still comes first, and the others only fill the list.
        both = "zzfallbackprobe zzsicknote"
        assert [c.filename for c in strict.sparse_search(both, limit=5, auth=auth)] == [names[1]]
        assert [c.filename for c in relaxed.sparse_search(both, limit=5, auth=auth)] == [
            names[1],
            names[0],
        ]
        assert [c.filename for c in relaxed.sparse_search(both, limit=1, auth=auth)] == [names[1]]

        other = RetrievalAuthContext(2, "compliance", ("compliance.read",), "User")
        assert relaxed.sparse_search(question, limit=5, auth=other) == []
    finally:
        for name in names:
            _remove_test_document(db, name)
