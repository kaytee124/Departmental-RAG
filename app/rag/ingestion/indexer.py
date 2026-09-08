"""Index Knowledge-folder documents into the vector store (+ optional DB registry)."""

from __future__ import annotations

import hashlib
import logging
import uuid
from pathlib import Path

from sqlalchemy.orm import Session

from app.core.constants import SEED_RAG_DEPARTMENT_KEYS
from app.models.rag_document import RagDocument
from app.rag.ingestion.chunker import chunk_text
from app.rag.ingestion.embedder import EmbeddingProvider
from app.rag.ingestion.parser import SUPPORTED_SUFFIXES, parse_file
from app.rag.schemas import ChunkRecord
from app.rag.store import PostgresVectorStore, VectorStore, build_point

logger = logging.getLogger("app.rag.ingestion")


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


class KnowledgeIndexer:
    def __init__(
        self,
        store: VectorStore,
        embedder: EmbeddingProvider,
        *,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap

    def index_department(
        self,
        documents_root: Path,
        department_id: str,
        *,
        db: Session | None = None,
        access_level: str = "department",
    ) -> dict[str, int]:
        if isinstance(self._store, PostgresVectorStore) and db is None:
            raise ValueError(
                "PostgresVectorStore indexing requires a DB session "
                "(rag_chunks.document_id FK to rag_documents)"
            )

        root = knowledge_dir(documents_root, department_id)
        root.mkdir(parents=True, exist_ok=True)
        indexed = 0
        skipped = 0
        chunks_total = 0
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in SUPPORTED_SUFFIXES:
                continue
            raw = path.read_bytes()
            digest = content_hash(raw)
            rel = str(path.relative_to(documents_root)).replace("\\", "/")
            if db is not None:
                existing = (
                    db.query(RagDocument).filter(RagDocument.relative_path == rel).one_or_none()
                )
                if (
                    existing
                    and existing.content_hash == digest
                    and existing.index_status == "indexed"
                ):
                    skipped += 1
                    continue
            text = parse_file(path)
            pieces = chunk_text(text, chunk_size=self.chunk_size, overlap=self.chunk_overlap)
            doc_key = str(uuid.uuid5(uuid.NAMESPACE_URL, rel))
            if isinstance(self._store, PostgresVectorStore) and db is not None:
                self._store.delete_by_document(doc_key, session=db)
            else:
                self._store.delete_by_document(doc_key)

            registry_id: int | None = None
            if db is not None:
                row = _upsert_db_row(
                    db,
                    department_id=department_id,
                    filename=path.name,
                    relative_path=rel,
                    digest=digest,
                    access_level=access_level,
                    chunk_count=len(pieces),
                )
                db.flush()
                registry_id = row.id

            points = []
            for i, piece in enumerate(pieces):
                chunk = ChunkRecord(
                    chunk_id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"{rel}#{i}")),
                    document_id=doc_key,
                    department_id=department_id,
                    filename=path.name,
                    text=piece,
                    access_level=access_level,
                )
                dense = self._embedder.embed(piece)
                points.append(build_point(chunk, dense, registry_document_id=registry_id))
            if points:
                if isinstance(self._store, PostgresVectorStore) and db is not None:
                    self._store.upsert(points, session=db)
                else:
                    self._store.upsert(points)
            chunks_total += len(points)
            indexed += 1
        if db is not None:
            db.commit()
        logger.info(
            "indexed department knowledge",
            extra={
                "department_id": department_id,
                "indexed": indexed,
                "skipped": skipped,
                "chunks": chunks_total,
            },
        )
        return {"indexed": indexed, "skipped": skipped, "chunks": chunks_total}


def _upsert_db_row(
    db: Session,
    *,
    department_id: str,
    filename: str,
    relative_path: str,
    digest: str,
    access_level: str,
    chunk_count: int,
) -> RagDocument:
    row = db.query(RagDocument).filter(RagDocument.relative_path == relative_path).one_or_none()
    if row is None:
        row = RagDocument(
            department_id=department_id,
            filename=filename,
            relative_path=relative_path,
            content_hash=digest,
            access_level=access_level,
            index_status="indexed",
            chunk_count=chunk_count,
            version=1,
        )
        db.add(row)
    else:
        row.content_hash = digest
        row.access_level = access_level
        row.index_status = "indexed"
        row.chunk_count = chunk_count
        row.version = int(row.version or 1) + 1
        row.filename = filename
    return row
