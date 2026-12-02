"""Integration: streaming indexer on Postgres (skips if DB/pgvector unavailable).

Covers what only the real store can show: one transaction per document, the
index fingerprint, document statuses and the batched upsert.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from app.db.session import SessionLocal
from app.models.rag_document import RagDocument
from app.rag.authz.filters import RetrievalAuthContext
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import EMBED_BATCH_SIZE, KnowledgeIndexer, ensure_knowledge_tree
from app.rag.store import PostgresVectorStore
from sqlalchemy import text

from tests.fixtures.rag_page_cache import write_cache_entry, write_fake_pdf

SENTENCE = "The settlement file is compared with the ledger line by line. "
DEPARTMENT = "hr"


@pytest.fixture
def pgvector_ready(db) -> None:
    try:
        db.execute(text("SELECT index_fingerprint FROM rag_documents LIMIT 0"))
        db.execute(text("SELECT 1 FROM rag_chunks LIMIT 0"))
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        pytest.skip(f"rag tables / pgvector not available: {exc!r}")


@pytest.fixture
def workspace(db, pgvector_ready, tmp_path: Path):
    """A private Knowledge folder; every row it creates is removed afterwards."""
    tag = f"zz-stream-{uuid.uuid4().hex[:10]}"
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {DEPARTMENT})
    folder = root / DEPARTMENT / "Knowledge" / tag
    folder.mkdir()
    try:
        yield root, folder, tag
    finally:
        db.rollback()
        db.execute(
            text("DELETE FROM rag_documents WHERE relative_path LIKE :pattern"),
            {"pattern": f"%/{tag}/%"},
        )  # rag_chunks rows go with them (ON DELETE CASCADE)
        db.commit()


def document(db, tag: str, name: str) -> RagDocument:
    db.expire_all()
    return db.query(RagDocument).filter(RagDocument.relative_path.like(f"%/{tag}/{name}")).one()


def chunk_rows(db, tag: str, name: str) -> list[dict]:
    rows = db.execute(
        text(
            """
            SELECT c.content, c.page, c.section
            FROM rag_chunks c JOIN rag_documents d ON d.id = c.document_id
            WHERE d.relative_path LIKE :pattern
            ORDER BY c.page NULLS FIRST, c.content
            """
        ),
        {"pattern": f"%/{tag}/{name}"},
    )
    return [dict(row) for row in rows.mappings()]


def make_indexer(**options) -> KnowledgeIndexer:
    options.setdefault("chunk_size", 300)
    options.setdefault("chunk_overlap", 30)
    embedder = options.pop("embedder", None) or HashEmbedder(dims=384)
    return KnowledgeIndexer(PostgresVectorStore(SessionLocal), embedder, **options)


def run(indexer: KnowledgeIndexer, root: Path, db, **options) -> dict[str, int]:
    """Index the department and return the stats for this test's own files only.

    The department folder under ``tmp_path`` holds nothing but this test's files,
    so the counts are exact even when the dev database has real documents.
    """
    return indexer.index_department(root, DEPARTMENT, db=db, **options)


def test_skip_needs_matching_hash_and_fingerprint(db, workspace) -> None:
    root, folder, tag = workspace
    (folder / "notes.md").write_text(
        "\n\n".join(f"Paragraph {n}. " + SENTENCE * 3 for n in range(10)), encoding="utf-8"
    )

    first = run(make_indexer(), root, db)
    assert (first["indexed"], first["skipped"]) == (1, 0)
    row = document(db, tag, "notes.md")
    assert row.index_status == "indexed"
    assert row.index_fingerprint and len(row.index_fingerprint) == 32
    assert row.version == 1
    assert row.chunk_count == first["chunks"] == len(chunk_rows(db, tag, "notes.md"))
    fingerprint = row.index_fingerprint

    # Same content, same pipeline: skipped.
    again = run(make_indexer(), root, db)
    assert (again["indexed"], again["skipped"]) == (0, 1)
    assert document(db, tag, "notes.md").version == 1

    # Same content, different chunk settings: re-indexed, chunks replaced.
    resized = run(make_indexer(chunk_size=600, chunk_overlap=60), root, db)
    assert (resized["indexed"], resized["skipped"]) == (1, 0)
    row = document(db, tag, "notes.md")
    assert row.index_fingerprint != fingerprint
    assert row.version == 2
    assert row.chunk_count == resized["chunks"] < first["chunks"]
    assert len(chunk_rows(db, tag, "notes.md")) == resized["chunks"]

    # --force re-indexes even when nothing changed.
    forced = run(make_indexer(chunk_size=600, chunk_overlap=60), root, db, force=True)
    assert (forced["indexed"], forced["skipped"]) == (1, 0)
    assert document(db, tag, "notes.md").version == 3


def test_rows_from_before_the_fingerprint_are_reindexed_once(db, workspace) -> None:
    root, folder, tag = workspace
    (folder / "old.md").write_text("Indexed before fingerprints existed.", encoding="utf-8")
    run(make_indexer(), root, db)

    db.execute(
        text("UPDATE rag_documents SET index_fingerprint = NULL WHERE relative_path LIKE :p"),
        {"p": f"%/{tag}/old.md"},
    )
    db.commit()

    assert run(make_indexer(), root, db)["indexed"] == 1
    assert document(db, tag, "old.md").index_fingerprint is not None
    assert run(make_indexer(), root, db)["skipped"] == 1


class FailsOnSecondBatch(HashEmbedder):
    model_name = "HashEmbedder"  # same embedder identity, so the fingerprint is unchanged

    def __init__(self) -> None:
        super().__init__(dims=384)
        self.calls = 0

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        if self.calls == 2:
            raise RuntimeError("embedding service went away")
        return super().embed_many(texts)


def test_failed_document_keeps_its_previous_chunks(db, workspace) -> None:
    """One transaction per document: a failure half-way leaves the old index intact."""
    root, folder, tag = workspace
    path = folder / "handbook.md"
    path.write_text("\n\n".join(f"Old {n}. " + SENTENCE * 3 for n in range(8)), encoding="utf-8")
    (folder / "later.md").write_text("A second document, handled after the bad one.", "utf-8")
    run(make_indexer(), root, db)
    before = chunk_rows(db, tag, "handbook.md")
    assert before and all("Old" in row["content"] for row in before)

    # New content needs more than one batch; the second batch blows up.
    path.write_text(
        "\n\n".join(f"New {n}. " + SENTENCE * 3 for n in range(3 * EMBED_BATCH_SIZE)),
        encoding="utf-8",
    )
    stats = run(make_indexer(embedder=FailsOnSecondBatch()), root, db)

    assert stats["failed"] == 1
    assert stats["skipped"] == 1  # the document after the failing one was still handled
    assert chunk_rows(db, tag, "handbook.md") == before  # nothing half-written
    row = document(db, tag, "handbook.md")
    assert row.index_status == "failed"
    assert row.version == 1

    recovered = run(make_indexer(), root, db)
    assert recovered["indexed"] == 1
    row = document(db, tag, "handbook.md")
    assert row.index_status == "indexed"
    assert row.version == 2
    after = chunk_rows(db, tag, "handbook.md")
    assert len(after) == row.chunk_count > 2 * EMBED_BATCH_SIZE  # batched upsert, every row there
    assert not any("Old" in row["content"] for row in after)


def test_unconverted_pdf_then_converted(db, workspace, tmp_path: Path) -> None:
    root, folder, tag = workspace
    digest = write_fake_pdf(folder / "policy.pdf", marker=tag)
    cache = tmp_path / "cache"
    options = {"pdf_backend": "cache", "page_cache_dir": cache, "pdf_engine": "marker-fast"}

    waiting = run(make_indexer(**options), root, db)
    assert waiting["needs_conversion"] == 1
    assert waiting["indexed"] == 0
    row = document(db, tag, "policy.pdf")
    assert row.index_status == "needs_conversion"
    assert row.chunk_count == 0
    assert chunk_rows(db, tag, "policy.pdf") == []

    write_cache_entry(
        cache,
        digest,
        "marker-fast",
        {
            1: ("ok", "# Travel policy\n\nAll travel needs approval. " + SENTENCE * 2),
            2: ("ok", "## 2. Per diem\n\nThe daily rate is 350 cedis. " + SENTENCE * 2),
        },
    )
    done = run(make_indexer(**options), root, db)
    assert (done["indexed"], done["needs_conversion"]) == (1, 0)
    assert document(db, tag, "policy.pdf").index_status == "indexed"
    rows = chunk_rows(db, tag, "policy.pdf")
    assert [(r["page"], r["section"]) for r in rows] == [
        (1, "Travel policy"),
        (2, "Travel policy > 2. Per diem"),
    ]

    # Page and section come back from both search legs.
    store = PostgresVectorStore(SessionLocal)
    auth = RetrievalAuthContext(1, DEPARTMENT, ("hr.read",), "User")
    dense = store.dense_search(
        HashEmbedder(dims=384).embed("daily rate 350 cedis per diem"), limit=50, auth=auth
    )
    hit = next(c for c in dense if c.filename == "policy.pdf" and "350 cedis" in c.text)
    assert (hit.page, hit.section) == (2, "Travel policy > 2. Per diem")
    sparse = store.sparse_search("daily rate cedis", limit=50, auth=auth)
    hit = next(c for c in sparse if c.filename == "policy.pdf")
    assert (hit.page, hit.section) == (2, "Travel policy > 2. Per diem")
