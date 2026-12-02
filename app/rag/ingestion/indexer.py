"""Index Knowledge-folder documents into the vector store (+ optional DB registry).

Documents are streamed: pages are read one at a time, chunked as they arrive and
embedded ``EMBED_BATCH_SIZE`` chunks at a time, so memory use does not depend on
the size of the document.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.constants import SEED_RAG_DEPARTMENT_KEYS
from app.models.rag_document import RagDocument
from app.rag.ingestion.chunker import TextChunk, chunk_pages
from app.rag.ingestion.embedder import EmbeddingProvider
from app.rag.ingestion.page_source import (
    SUPPORTED_SUFFIXES,
    NeedsConversion,
    PageSource,
    open_page_source,
    sha256_file,
)
from app.rag.schemas import ChunkRecord
from app.rag.store import PostgresVectorStore, VectorStore, build_point

logger = logging.getLogger("app.rag.ingestion")

EMBED_BATCH_SIZE = 64
# Bump when chunking changes in a way that should re-index every document.
# 3: a figure description stays together, or carries its label on every part.
CHUNKER_VERSION = 3

STATUS_INDEXING = "indexing"
STATUS_INDEXED = "indexed"
STATUS_NEEDS_CONVERSION = "needs_conversion"
STATUS_FAILED = "failed"


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def knowledge_dir(documents_root: Path, department_id: str) -> Path:
    return documents_root / department_id / "Knowledge"


def ensure_knowledge_tree(
    documents_root: Path,
    departments: set[str] | frozenset[str] | None = None,
) -> None:
    for dept in departments if departments is not None else SEED_RAG_DEPARTMENT_KEYS:
        for sub in ("Knowledge", "Working", "Temporary"):
            (documents_root / dept / sub).mkdir(parents=True, exist_ok=True)


def _batched[T](items: Iterable[T], size: int) -> Iterator[list[T]]:
    batch: list[T] = []
    for item in items:
        batch.append(item)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


def embedder_identity(embedder: EmbeddingProvider) -> str:
    identity = getattr(embedder, "identity", None)
    if identity:
        return str(identity)
    name = getattr(embedder, "model_name", None) or type(embedder).__name__
    return f"{name}:{embedder.dims}"


def document_title(filename: str) -> str:
    """``leave_policy_2025.pdf`` -> ``leave policy 2025``: the file name as words."""
    return " ".join(Path(filename).stem.replace("_", " ").replace("-", " ").split())


def embedding_text(chunk: TextChunk, filename: str) -> str:
    """A chunk with its document title and heading path in front, for the embedder.

    A passage such as "The limit is 30 days." says nothing about what the limit
    applies to; the title and the headings above it do.
    """
    head = " > ".join(part for part in (document_title(filename), chunk.section) if part)
    return f"{head}\n\n{chunk.text}" if head else chunk.text


class KnowledgeIndexer:
    def __init__(
        self,
        store: VectorStore,
        embedder: EmbeddingProvider,
        *,
        chunk_size: int = 1000,
        chunk_overlap: int = 100,
        pdf_backend: str = "pypdf",
        page_cache_dir: Path | str | None = None,
        pdf_engine: str = "",
        embed_batch_size: int = EMBED_BATCH_SIZE,
        embed_context: bool = False,
        compact_tables: bool = False,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.pdf_backend = pdf_backend
        self.page_cache_dir = Path(page_cache_dir) if page_cache_dir else None
        self.pdf_engine = pdf_engine
        self.embed_batch_size = max(1, embed_batch_size)
        # Embed each chunk together with its document title and heading path.
        self.embed_context = embed_context
        # Take the column padding out of Markdown tables before they are chunked.
        self.compact_tables = compact_tables

    def fingerprint(self, parser_id: str) -> str:
        """Identify the pipeline that produced a document's chunks.

        A document is skipped only when its content hash and this fingerprint are
        both unchanged, so switching the PDF engine, the chunk settings or the
        embedding model re-indexes it, and re-converted cache pages do too.
        """
        parts = {
            "parser": parser_id,
            "chunker": CHUNKER_VERSION,
            "chunk_size": self.chunk_size,
            "chunk_overlap": self.chunk_overlap,
            "embedder": embedder_identity(self._embedder),
        }
        if self.embed_context:
            parts["embed_context"] = True
        if self.compact_tables:
            parts["compact_tables"] = True
        payload = json.dumps(parts, sort_keys=True)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]

    def index_department(
        self,
        documents_root: Path,
        department_id: str,
        *,
        db: Session | None = None,
        access_level: str = "department",
        force: bool = False,
    ) -> dict[str, int]:
        """Index every supported file under the department's Knowledge folder.

        Returns counts: ``indexed``, ``skipped`` (unchanged), ``chunks``,
        ``needs_conversion`` (PDFs waiting for ``pdf-convert``), ``failed``
        (documents that raised) and ``failed_pages`` (pages whose text could not
        be recovered in documents that were indexed).
        """
        if isinstance(self._store, PostgresVectorStore) and db is None:
            raise ValueError(
                "PostgresVectorStore indexing requires a DB session "
                "(rag_chunks.document_id FK to rag_documents)"
            )

        root = knowledge_dir(documents_root, department_id)
        root.mkdir(parents=True, exist_ok=True)
        stats = {
            "indexed": 0,
            "skipped": 0,
            "chunks": 0,
            "needs_conversion": 0,
            "failed": 0,
            "failed_pages": 0,
        }
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            rel = str(path.relative_to(documents_root)).replace("\\", "/")
            try:
                self._index_file(
                    path,
                    rel=rel,
                    department_id=department_id,
                    access_level=access_level,
                    db=db,
                    force=force,
                    stats=stats,
                )
            except Exception:  # noqa: BLE001 - one bad document must not stop the rest
                logger.exception("indexing failed", extra={"path": rel})
                stats["failed"] += 1
                if db is not None:
                    db.rollback()
                    _set_status(db, rel, STATUS_FAILED)

        logger.info("indexed department knowledge", extra={"department_id": department_id, **stats})
        return stats

    def purge_missing_documents(
        self,
        documents_root: Path,
        department_id: str,
        *,
        db: Session,
    ) -> dict[str, int]:
        """Remove registry rows (and chunks) for Knowledge files that no longer exist on disk."""
        root = knowledge_dir(documents_root, department_id)
        on_disk: set[str] = set()
        if root.is_dir():
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                    continue
                rel = str(path.relative_to(documents_root)).replace("\\", "/")
                on_disk.add(rel)

        rows = db.query(RagDocument).filter(RagDocument.department_id == department_id).all()
        purged = 0
        for row in rows:
            if row.relative_path in on_disk:
                continue
            doc_key = str(uuid.uuid5(uuid.NAMESPACE_URL, row.relative_path))
            self._delete_chunks(doc_key, db)
            db.delete(row)
            purged += 1
        if purged:
            db.commit()
            logger.info(
                "purged missing knowledge documents",
                extra={"department_id": department_id, "purged": purged},
            )
        return {"purged": purged}

    def sync_department(
        self,
        documents_root: Path,
        department_id: str,
        *,
        db: Session | None = None,
        access_level: str = "department",
        force: bool = False,
    ) -> dict[str, int]:
        """Index new/changed files and purge DB rows for deleted Knowledge files."""
        stats = self.index_department(
            documents_root,
            department_id,
            db=db,
            access_level=access_level,
            force=force,
        )
        if db is not None:
            stats.update(self.purge_missing_documents(documents_root, department_id, db=db))
        else:
            stats.setdefault("purged", 0)
        return stats

    def _index_file(
        self,
        path: Path,
        *,
        rel: str,
        department_id: str,
        access_level: str,
        db: Session | None,
        force: bool,
        stats: dict[str, int],
    ) -> None:
        digest = sha256_file(path)
        existing = (
            db.query(RagDocument).filter(RagDocument.relative_path == rel).one_or_none()
            if db is not None
            else None
        )

        try:
            source = open_page_source(
                path,
                pdf_backend=self.pdf_backend,
                cache_dir=self.page_cache_dir,
                engine=self.pdf_engine,
                sha256=digest,
            )
        except NeedsConversion as exc:
            # Not indexed with a weaker parser. Chunks of an earlier version stay
            # searchable until the converted pages arrive.
            stats["needs_conversion"] += 1
            logger.warning(
                "PDF needs conversion before it can be indexed",
                extra={"path": rel, "engine": exc.engine, "reason": exc.reason},
            )
            if db is not None:
                if existing is None:
                    db.add(
                        RagDocument(
                            department_id=department_id,
                            filename=path.name,
                            relative_path=rel,
                            content_hash=digest,
                            access_level=access_level,
                            index_status=STATUS_NEEDS_CONVERSION,
                            chunk_count=0,
                            version=0,
                        )
                    )
                else:
                    existing.index_status = STATUS_NEEDS_CONVERSION
                db.commit()
            return

        fingerprint = self.fingerprint(source.parser_id)
        if (
            not force
            and existing is not None
            and existing.content_hash == digest
            and existing.index_fingerprint == fingerprint
            and existing.index_status == STATUS_INDEXED
        ):
            stats["skipped"] += 1
            return

        doc_key = str(uuid.uuid5(uuid.NAMESPACE_URL, rel))
        registry_id: int | None = None
        if db is not None:
            # Committed on its own so a crash mid-document leaves "indexing" behind
            # and the next run picks the document up again.
            if existing is None:
                existing = RagDocument(
                    department_id=department_id,
                    filename=path.name,
                    relative_path=rel,
                    content_hash=digest,
                    access_level=access_level,
                    index_status=STATUS_INDEXING,
                    chunk_count=0,
                    version=0,
                )
                db.add(existing)
            else:
                existing.index_status = STATUS_INDEXING
            db.commit()
            registry_id = existing.id

        # From here to the commit below is one transaction: the old chunks are
        # replaced by the new ones atomically, or not at all.
        self._delete_chunks(doc_key, db)
        chunk_count = self._write_chunks(
            source,
            rel=rel,
            doc_key=doc_key,
            department_id=department_id,
            filename=path.name,
            access_level=access_level,
            registry_id=registry_id,
            db=db,
        )

        if db is not None and existing is not None:
            existing.filename = path.name
            existing.content_hash = digest
            existing.access_level = access_level
            existing.index_fingerprint = fingerprint
            existing.index_status = STATUS_INDEXED
            existing.chunk_count = chunk_count
            existing.version = int(existing.version or 0) + 1
            db.commit()

        stats["indexed"] += 1
        stats["chunks"] += chunk_count
        if source.failed_pages:
            stats["failed_pages"] += len(source.failed_pages)
            logger.warning(
                "document indexed with unreadable pages",
                extra={
                    "path": rel,
                    "failed_pages": len(source.failed_pages),
                    "first_failed_pages": source.failed_pages[:20],
                },
            )

    def _delete_chunks(self, doc_key: str, db: Session | None) -> None:
        if isinstance(self._store, PostgresVectorStore) and db is not None:
            self._store.delete_by_document(doc_key, session=db)
        else:
            self._store.delete_by_document(doc_key)

    def _write_chunks(
        self,
        source: PageSource,
        *,
        rel: str,
        doc_key: str,
        department_id: str,
        filename: str,
        access_level: str,
        registry_id: int | None,
        db: Session | None,
    ) -> int:
        chunks: Iterator[TextChunk] = chunk_pages(
            ((page.number, page.text) for page in source.pages()),
            chunk_size=self.chunk_size,
            overlap=self.chunk_overlap,
            compact_tables=self.compact_tables,
        )
        count = 0
        for batch in _batched(chunks, self.embed_batch_size):
            vectors = self._embedder.embed_many(
                [
                    embedding_text(chunk, filename) if self.embed_context else chunk.text
                    for chunk in batch
                ]
            )
            points = []
            for chunk, vector in zip(batch, vectors, strict=True):
                record = ChunkRecord(
                    chunk_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rel}#{count}")),
                    document_id=doc_key,
                    department_id=department_id,
                    filename=filename,
                    text=chunk.text,
                    access_level=access_level,
                    page=chunk.page,
                    section=chunk.section,
                )
                points.append(build_point(record, vector, registry_document_id=registry_id))
                count += 1
            if isinstance(self._store, PostgresVectorStore) and db is not None:
                self._store.upsert(points, session=db)
            else:
                self._store.upsert(points)
        return count


def _set_status(db: Session, relative_path: str, status: str) -> None:
    row = db.query(RagDocument).filter(RagDocument.relative_path == relative_path).one_or_none()
    if row is not None:
        row.index_status = status
        db.commit()
