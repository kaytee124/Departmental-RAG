"""Streaming indexer on the in-memory store: batching, page cache, citations metadata."""

from __future__ import annotations

from pathlib import Path

from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import (
    EMBED_BATCH_SIZE,
    KnowledgeIndexer,
    ensure_knowledge_tree,
)
from app.rag.store import InMemoryVectorStore

from tests.fixtures.rag_page_cache import write_cache_entry, write_fake_pdf

SENTENCE = "The settlement file is compared with the ledger line by line. "


class CountingEmbedder(HashEmbedder):
    """Records how many texts each embed_many call received."""

    def __init__(self) -> None:
        super().__init__(dims=384)
        self.batches: list[int] = []

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        self.batches.append(len(texts))
        return super().embed_many(texts)


def knowledge(tmp_path: Path, department: str = "hr") -> tuple[Path, Path]:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {department})
    return root, root / department / "Knowledge"


def test_chunks_are_embedded_in_batches_of_64(tmp_path: Path) -> None:
    root, folder = knowledge(tmp_path)
    paragraphs = [f"Paragraph {n}. " + SENTENCE * 3 for n in range(400)]
    (folder / "handbook.md").write_text("\n\n".join(paragraphs), encoding="utf-8")
    store = InMemoryVectorStore()
    embedder = CountingEmbedder()

    stats = KnowledgeIndexer(store, embedder, chunk_size=300, chunk_overlap=30).index_department(
        root, "hr"
    )

    assert stats["chunks"] == len(store.points) > 3 * EMBED_BATCH_SIZE
    assert max(embedder.batches) == EMBED_BATCH_SIZE
    assert embedder.batches[:-1] == [EMBED_BATCH_SIZE] * (len(embedder.batches) - 1)
    assert sum(embedder.batches) == stats["chunks"]
    # Chunk ids are unique and stable: document path + running number.
    assert len({p.point_id for p in store.points}) == len(store.points)


def test_stats_keys_for_a_plain_run(tmp_path: Path) -> None:
    root, folder = knowledge(tmp_path)
    (folder / "leave.md").write_text("Employees receive 20 days of annual leave.", "utf-8")

    stats = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder()).index_department(root, "hr")

    assert stats == {
        "indexed": 1,
        "skipped": 0,
        "chunks": 1,
        "needs_conversion": 0,
        "failed": 0,
        "failed_pages": 0,
    }


def test_unconverted_pdf_is_reported_and_left_unindexed(tmp_path: Path) -> None:
    root, folder = knowledge(tmp_path)
    write_fake_pdf(folder / "scan.pdf")
    (folder / "leave.md").write_text("Employees receive 20 days of annual leave.", "utf-8")
    store = InMemoryVectorStore()
    indexer = KnowledgeIndexer(
        store,
        HashEmbedder(),
        pdf_backend="cache",
        page_cache_dir=tmp_path / "cache",
        pdf_engine="marker-fast",
    )

    stats = indexer.index_department(root, "hr")

    assert stats["needs_conversion"] == 1
    assert stats["indexed"] == 1  # the Markdown file is unaffected
    assert stats["failed"] == 0
    assert {p.payload["filename"] for p in store.points} == {"leave.md"}


def test_cached_pages_are_indexed_with_page_and_section(tmp_path: Path) -> None:
    root, folder = knowledge(tmp_path)
    digest = write_fake_pdf(folder / "policy.pdf")
    cache = tmp_path / "cache"
    write_cache_entry(
        cache,
        digest,
        "marker-fast",
        {
            1: ("ok", "# Travel policy\n\nAll travel needs approval. " + SENTENCE * 4),
            2: ("ok", "## 2. Per diem\n\nThe daily rate is 350 cedis. " + SENTENCE * 4),
            3: ("empty", None),
            4: ("failed", None),
            5: ("escalated", "Receipts are required above 50 cedis. " + SENTENCE * 4),
        },
    )
    store = InMemoryVectorStore()
    indexer = KnowledgeIndexer(
        store,
        HashEmbedder(),
        pdf_backend="cache",
        page_cache_dir=cache,
        pdf_engine="marker-fast",
    )

    stats = indexer.index_department(root, "hr")

    assert stats["indexed"] == 1
    assert stats["needs_conversion"] == 0
    assert stats["failed_pages"] == 1  # page 4 is reported, not silently dropped
    by_fact = {
        fact: next(p.payload for p in store.points if fact in p.payload["text"])
        for fact in ("travel needs approval", "350 cedis", "Receipts are required")
    }
    assert by_fact["travel needs approval"]["page"] == 1
    assert by_fact["travel needs approval"]["section"] == "Travel policy"
    assert by_fact["350 cedis"]["page"] == 2
    assert by_fact["350 cedis"]["section"] == "Travel policy > 2. Per diem"
    assert by_fact["Receipts are required"]["page"] == 5
    assert by_fact["Receipts are required"]["section"] == "Travel policy > 2. Per diem"


def test_reindexing_replaces_a_documents_chunks(tmp_path: Path) -> None:
    root, folder = knowledge(tmp_path)
    path = folder / "notes.md"
    path.write_text("\n\n".join(f"Old paragraph {n}. " + SENTENCE * 4 for n in range(12)), "utf-8")
    store = InMemoryVectorStore()
    indexer = KnowledgeIndexer(store, HashEmbedder(), chunk_size=300, chunk_overlap=30)
    indexer.index_department(root, "hr")
    assert len(store.points) > 6

    path.write_text("One new paragraph only.", "utf-8")
    stats = indexer.index_department(root, "hr")

    assert stats["chunks"] == 1
    assert [p.payload["text"] for p in store.points] == ["One new paragraph only."]


def test_fingerprint_tracks_the_whole_pipeline() -> None:
    def make(**options) -> KnowledgeIndexer:
        return KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(), **options)

    base = make().fingerprint("pypdf")

    assert make().fingerprint("pypdf") == base
    assert make().fingerprint("cache:marker-fast:abc") != base  # PDF engine
    assert make(chunk_size=800).fingerprint("pypdf") != base  # chunk settings
    assert make(chunk_overlap=50).fingerprint("pypdf") != base
    other_embedder = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(dims=128))
    assert other_embedder.fingerprint("pypdf") != base  # embedding model
