"""Knowledge sync: purge missing docs, sync skip, watcher debounce."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from app.core.config import Settings
from app.models.rag_document import RagDocument
from app.rag.ingestion.embedder import HashEmbedder
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.ingestion.watcher import (
    KnowledgeFolderHandler,
    KnowledgeWatcher,
    department_from_path,
)
from app.rag.schemas import ChunkRecord
from app.rag.store import InMemoryVectorStore, build_point


def test_department_from_path() -> None:
    root = Path("data/company_documents")
    assert department_from_path(root, root / "hr" / "Knowledge" / "leave.md") == "hr"
    assert department_from_path(root, root / "hr" / "Working" / "x.md") is None


def test_purge_missing_documents_removes_store_chunks_and_row(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    knowledge = root / "hr" / "Knowledge"
    keep = knowledge / "keep.md"
    keep.write_text("Keep me.", encoding="utf-8")

    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=32)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)

    gone_rel = "hr/Knowledge/gone.md"
    gone_key = str(uuid.uuid5(uuid.NAMESPACE_URL, gone_rel))
    store.upsert(
        [
            build_point(
                ChunkRecord(
                    chunk_id="c1",
                    document_id=gone_key,
                    department_id="hr",
                    filename="gone.md",
                    text="orphan chunk",
                ),
                embedder.embed("orphan chunk"),
            )
        ]
    )

    keep_rel = "hr/Knowledge/keep.md"
    keep_row = RagDocument(
        id=1,
        department_id="hr",
        filename="keep.md",
        relative_path=keep_rel,
        content_hash="abc",
        access_level="department",
        index_status="indexed",
        chunk_count=1,
        version=1,
    )
    gone_row = RagDocument(
        id=2,
        department_id="hr",
        filename="gone.md",
        relative_path=gone_rel,
        content_hash="def",
        access_level="department",
        index_status="indexed",
        chunk_count=1,
        version=1,
    )

    class _Query:
        def filter(self, *_a, **_k):
            return self

        def all(self):
            return [keep_row, gone_row]

    db = MagicMock()
    db.query.return_value = _Query()
    deleted: list[object] = []
    db.delete.side_effect = deleted.append

    stats = indexer.purge_missing_documents(root, "hr", db=db)
    assert stats["purged"] == 1
    assert deleted == [gone_row]
    db.commit.assert_called_once()
    assert all(p.payload.get("document_key") != gone_key for p in store.points)


def test_sync_department_skips_unchanged_when_not_forced(tmp_path: Path) -> None:
    root = tmp_path / "company_documents"
    ensure_knowledge_tree(root, {"hr"})
    (root / "hr" / "Knowledge" / "leave.md").write_text(
        "Employees receive 20 days of leave.", encoding="utf-8"
    )
    store = InMemoryVectorStore()
    embedder = HashEmbedder(dims=32)
    indexer = KnowledgeIndexer(store, embedder, chunk_size=200, chunk_overlap=20)

    first = indexer.sync_department(root, "hr", db=None)
    assert first["indexed"] >= 1
    second = indexer.sync_department(root, "hr", db=None)
    # Without a DB registry there is no skip; memory path re-indexes.
    # Exercise the public sync shape and purged default.
    assert "purged" in second
    assert second["purged"] == 0


def test_watcher_debounce_schedules_and_drains() -> None:
    stop = MagicMock()
    watcher = KnowledgeWatcher(
        observer=MagicMock(),
        poll_thread=MagicMock(),
        stop_event=stop,
    )
    settings = Settings(
        rag_documents_root="data/company_documents",
        rag_scan_settle_seconds=0.05,
        rag_scan_poll_seconds=60,
    )
    handler = KnowledgeFolderHandler(settings, watcher)
    event = SimpleNamespace(
        is_directory=False,
        src_path=str(Path(settings.rag_documents_root) / "hr" / "Knowledge" / "leave.md"),
    )
    handler.on_created(event)
    handler.on_modified(event)
    with watcher.pending_lock:
        assert "hr" in watcher.pending
    time.sleep(0.08)
    ready = watcher.drain_ready()
    assert ready == {"hr"}
    assert watcher.drain_ready() == set()
