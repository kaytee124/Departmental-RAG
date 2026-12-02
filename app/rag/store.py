"""Vector store abstraction — in-memory (tests) or Postgres pgvector + FTS."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.rag.authz.filters import RetrievalAuthContext, chunk_is_visible, visibility_sql
from app.rag.ingestion.embedder import sparse_embed
from app.rag.schemas import ChunkRecord, RetrievedChunk

EMBEDDING_DIMS = 384


@dataclass
class StoredPoint:
    point_id: str
    dense: list[float]
    sparse: dict[str, float]
    payload: dict[str, Any]


class VectorStore(Protocol):
    def upsert(self, points: list[StoredPoint]) -> None: ...

    def delete_by_document(self, document_key: str) -> None: ...

    def dense_search(
        self,
        vector: list[float],
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]: ...

    def sparse_search(
        self,
        query: str,
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]: ...


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


def _sparse_score(query: dict[str, float], doc: dict[str, float]) -> float:
    if not query or not doc:
        return 0.0
    return sum(query.get(k, 0.0) * v for k, v in doc.items())


def _normalize_embedding(vector: list[float], *, dims: int = EMBEDDING_DIMS) -> list[float]:
    if len(vector) == dims:
        return vector
    if len(vector) > dims:
        return vector[:dims]
    return vector + [0.0] * (dims - len(vector))


def _payload_visible(payload: dict[str, Any], auth: RetrievalAuthContext) -> bool:
    roles = payload.get("allowed_roles") or []
    if isinstance(roles, str):
        roles = [r.strip() for r in roles.split(",") if r.strip()]
    return chunk_is_visible(
        str(payload.get("department_id", "")),
        str(payload.get("access_level", "department")),
        tuple(roles),
        auth,
    )


@dataclass
class InMemoryVectorStore:
    """Process-local hybrid index used for unit tests without Postgres."""

    points: list[StoredPoint] = field(default_factory=list)

    def upsert(self, points: list[StoredPoint]) -> None:
        by_id = {p.point_id: p for p in self.points}
        for p in points:
            by_id[p.point_id] = p
        self.points = list(by_id.values())

    def delete_by_document(self, document_key: str) -> None:
        self.points = [
            p
            for p in self.points
            if p.payload.get("document_key", p.payload.get("document_id")) != document_key
        ]

    def dense_search(
        self,
        vector: list[float],
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]:
        scored: list[tuple[float, StoredPoint]] = []
        for p in self.points:
            if not _payload_visible(p.payload, auth):
                continue
            scored.append((_cosine(vector, p.dense), p))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [_to_retrieved(score, p) for score, p in scored[:limit]]

    def sparse_search(
        self,
        query: str,
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]:
        sparse = sparse_embed(query)
        scored: list[tuple[float, StoredPoint]] = []
        for p in self.points:
            if not _payload_visible(p.payload, auth):
                continue
            scored.append((_sparse_score(sparse, p.sparse), p))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [_to_retrieved(score, p) for score, p in scored[:limit] if score > 0]


def _to_retrieved(score: float, p: StoredPoint) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=str(p.payload.get("chunk_id", p.point_id)),
        document_id=str(p.payload.get("document_key", p.payload.get("document_id", ""))),
        department_id=str(p.payload.get("department_id", "")),
        filename=str(p.payload.get("filename", "")),
        text=str(p.payload.get("text", "")),
        score=float(score),
        access_level=str(p.payload.get("access_level", "department")),
        page=p.payload.get("page"),
        section=p.payload.get("section"),
    )


_UPSERT_SQL = text(
    """
    INSERT INTO rag_chunks (
        document_id, chunk_id, document_key, department_id,
        access_level, allowed_roles, filename, page, section,
        content, embedding
    ) VALUES (
        :document_id, :chunk_id, :document_key, :department_id,
        :access_level, :allowed_roles, :filename, :page, :section,
        :content, CAST(:embedding AS vector)
    )
    ON CONFLICT (document_id, chunk_id) DO UPDATE SET
        document_key = EXCLUDED.document_key,
        department_id = EXCLUDED.department_id,
        access_level = EXCLUDED.access_level,
        allowed_roles = EXCLUDED.allowed_roles,
        filename = EXCLUDED.filename,
        page = EXCLUDED.page,
        section = EXCLUDED.section,
        content = EXCLUDED.content,
        embedding = EXCLUDED.embedding
    """
)

# pgvector 0.8.0 added iterative index scans.
_ITERATIVE_SCAN_MIN_VERSION = (0, 8, 0)


def _vector_literal(embedding: list[float]) -> str:
    return "[" + ",".join(str(float(x)) for x in embedding) + "]"


def _parse_version(value: str | None) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in (value or "").split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


class PostgresVectorStore:
    """Dense (pgvector) + sparse (Postgres FTS) store on DATABASE_URL."""

    def __init__(
        self,
        session_factory: Callable[[], Session] | sessionmaker[Session],
        *,
        dims: int = EMBEDDING_DIMS,
        sparse_fallback: bool = False,
    ) -> None:
        self._session_factory = session_factory
        self._dims = dims
        self._sparse_fallback = sparse_fallback
        self._iterative_scan: bool | None = None  # unknown until the first dense search

    def _supports_iterative_scan(self, session: Session) -> bool:
        if self._iterative_scan is None:
            version = session.execute(
                text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            ).scalar()
            self._iterative_scan = _parse_version(version) >= _ITERATIVE_SCAN_MIN_VERSION
        return self._iterative_scan

    def upsert(self, points: list[StoredPoint], *, session: Session | None = None) -> None:
        """Insert or update a batch of chunks in one round trip (executemany)."""
        if not points:
            return
        rows: list[dict[str, Any]] = []
        for p in points:
            registry_id = p.payload.get("registry_document_id")
            if registry_id is None:
                raise ValueError(
                    "PostgresVectorStore requires payload['registry_document_id'] "
                    "(rag_documents.id)"
                )
            embedding = _normalize_embedding(p.dense, dims=self._dims)
            roles = p.payload.get("allowed_roles") or None
            if isinstance(roles, tuple):
                roles = list(roles)
            rows.append(
                {
                    "document_id": int(registry_id),
                    "chunk_id": str(p.payload.get("chunk_id", p.point_id)),
                    "document_key": str(
                        p.payload.get("document_key", p.payload.get("document_id", ""))
                    ),
                    "department_id": str(p.payload.get("department_id", "")),
                    "access_level": str(p.payload.get("access_level", "department")),
                    "allowed_roles": roles if roles else None,
                    "filename": str(p.payload.get("filename", "")),
                    "page": p.payload.get("page"),
                    "section": p.payload.get("section"),
                    "content": str(p.payload.get("text", "")),
                    "embedding": _vector_literal(embedding),
                }
            )
        owns = session is None
        session = session or self._session_factory()
        try:
            session.execute(_UPSERT_SQL, rows)
            if owns:
                session.commit()
        except Exception:
            if owns:
                session.rollback()
            raise
        finally:
            if owns:
                session.close()

    def delete_by_document(self, document_key: str, *, session: Session | None = None) -> None:
        owns = session is None
        session = session or self._session_factory()
        try:
            session.execute(
                text("DELETE FROM rag_chunks WHERE document_key = :document_key"),
                {"document_key": document_key},
            )
            if owns:
                session.commit()
        except Exception:
            if owns:
                session.rollback()
            raise
        finally:
            if owns:
                session.close()

    def dense_search(
        self,
        vector: list[float],
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]:
        embedding = _normalize_embedding(vector, dims=self._dims)
        vis_sql, params = visibility_sql(auth)
        params = {
            **params,
            "embedding": _vector_literal(embedding),
            "limit": limit,
        }
        sql = f"""
            SELECT chunk_id, document_key, department_id, filename, content,
                   access_level, page, section,
                   1 - (embedding <=> CAST(:embedding AS vector)) AS score
            FROM rag_chunks
            WHERE {vis_sql}
            ORDER BY embedding <=> CAST(:embedding AS vector)
            LIMIT :limit
        """
        session = self._session_factory()
        try:
            if self._supports_iterative_scan(session):
                # With an HNSW index the visibility filter is applied after the
                # index returns its candidates. A user who may see only a small
                # part of the corpus would get fewer than `limit` rows; iterative
                # scan keeps reading the index until the limit is met. SET LOCAL
                # lasts for this transaction only.
                session.execute(text("SET LOCAL hnsw.iterative_scan = strict_order"))
            rows = session.execute(text(sql), params).mappings().all()
            return [
                RetrievedChunk(
                    chunk_id=str(r["chunk_id"]),
                    document_id=str(r["document_key"]),
                    department_id=str(r["department_id"]),
                    filename=str(r["filename"]),
                    text=str(r["content"]),
                    score=float(r["score"] or 0.0),
                    access_level=str(r["access_level"] or "department"),
                    page=r["page"],
                    section=r["section"],
                )
                for r in rows
            ]
        finally:
            session.close()

    def sparse_search(
        self,
        query: str,
        *,
        limit: int,
        auth: RetrievalAuthContext,
    ) -> list[RetrievedChunk]:
        """Keyword search: chunks that hold every word of the query, best first.

        A question worded differently from the document rarely has all of its
        words in one chunk, and then this finds nothing. With ``sparse_fallback``
        the rest of the list, up to ``limit``, is filled with chunks that hold
        some of the words, ranked the same way, after the full matches.
        """
        vis_sql, params = visibility_sql(auth)
        params = {**params, "query_text": query, "limit": limit}
        columns = """chunk_id, document_key, department_id, filename, content,
                   access_level, page, section"""
        every_word = f"""
            SELECT {columns},
                   ts_rank_cd(
                       content_tsv,
                       websearch_to_tsquery('english', :query_text)
                   ) AS score
            FROM rag_chunks
            WHERE content_tsv @@ websearch_to_tsquery('english', :query_text)
              AND {vis_sql}
            ORDER BY score DESC
            LIMIT :limit
        """
        # The same words joined by OR. plainto_tsquery drops stop words and
        # stems, so the two queries agree on what a word is.
        any_word = f"""
            WITH q AS (
                SELECT replace(
                    plainto_tsquery('english', :query_text)::text, '&', '|'
                )::tsquery AS query
            )
            SELECT {columns}, ts_rank_cd(content_tsv, q.query) AS score
            FROM rag_chunks, q
            WHERE content_tsv @@ q.query
              AND NOT (chunk_id = ANY(CAST(:found AS text[])))
              AND {vis_sql}
            ORDER BY score DESC
            LIMIT :limit
        """
        session = self._session_factory()
        try:
            rows = list(session.execute(text(every_word), params).mappings().all())
            rows = [r for r in rows if float(r["score"] or 0.0) > 0]
            if self._sparse_fallback and len(rows) < limit:
                more = session.execute(
                    text(any_word),
                    {
                        **params,
                        "limit": limit - len(rows),
                        "found": [str(r["chunk_id"]) for r in rows],
                    },
                ).mappings()
                rows += [r for r in more if float(r["score"] or 0.0) > 0]
            return [
                RetrievedChunk(
                    chunk_id=str(r["chunk_id"]),
                    document_id=str(r["document_key"]),
                    department_id=str(r["department_id"]),
                    filename=str(r["filename"]),
                    text=str(r["content"]),
                    score=float(r["score"] or 0.0),
                    access_level=str(r["access_level"] or "department"),
                    page=r["page"],
                    section=r["section"],
                )
                for r in rows
            ]
        finally:
            session.close()


def build_point(
    chunk: ChunkRecord,
    dense: list[float],
    *,
    registry_document_id: int | None = None,
) -> StoredPoint:
    return StoredPoint(
        point_id=chunk.chunk_id,
        dense=_normalize_embedding(dense),
        sparse=sparse_embed(chunk.text),
        payload={
            "chunk_id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "document_key": chunk.document_id,
            "registry_document_id": registry_document_id,
            "department_id": chunk.department_id,
            "filename": chunk.filename,
            "text": chunk.text,
            "access_level": chunk.access_level,
            "allowed_roles": list(chunk.allowed_roles),
            "version": chunk.version,
            "page": chunk.page,
            "section": chunk.section,
        },
    )


def create_vector_store(
    backend: str,
    *,
    session_factory: Callable[[], Session] | sessionmaker[Session] | None = None,
    dims: int = EMBEDDING_DIMS,
    sparse_fallback: bool = False,
) -> InMemoryVectorStore | PostgresVectorStore:
    """``sparse_fallback`` only concerns Postgres: the in-memory store's keyword
    search already ranks chunks that hold some of the query's words."""
    mode = (backend or "postgres").strip().lower()
    if mode in {"memory", ":memory:", "mem"}:
        return InMemoryVectorStore()
    if mode != "postgres":
        raise ValueError(f"Unsupported RAG_VECTOR_BACKEND={backend!r}; use postgres|memory")
    if session_factory is None:
        from app.db.session import SessionLocal

        session_factory = SessionLocal
    return PostgresVectorStore(session_factory, dims=dims, sparse_fallback=sparse_fallback)
