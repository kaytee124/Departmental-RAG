"""Vector store abstraction — in-memory default; Qdrant when URL is not :memory:."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.rag.ingestion.embedder import sparse_embed
from app.rag.schemas import ChunkRecord, RetrievedChunk


@dataclass
class StoredPoint:
    point_id: str
    dense: list[float]
    sparse: dict[str, float]
    payload: dict[str, Any]


class VectorStore(Protocol):
    def upsert(self, points: list[StoredPoint]) -> None: ...

    def delete_by_document(self, document_id: str) -> None: ...

    def dense_search(
        self, vector: list[float], *, limit: int, payload_pred: Any
    ) -> list[RetrievedChunk]: ...

    def sparse_search(
        self, sparse: dict[str, float], *, limit: int, payload_pred: Any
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


@dataclass
class InMemoryVectorStore:
    """Process-local hybrid index used for CI and `:memory:` mode."""

    points: list[StoredPoint] = field(default_factory=list)

    def upsert(self, points: list[StoredPoint]) -> None:
        by_id = {p.point_id: p for p in self.points}
        for p in points:
            by_id[p.point_id] = p
        self.points = list(by_id.values())

    def delete_by_document(self, document_id: str) -> None:
        self.points = [p for p in self.points if p.payload.get("document_id") != document_id]

    def dense_search(
        self, vector: list[float], *, limit: int, payload_pred: Any
    ) -> list[RetrievedChunk]:
        scored: list[tuple[float, StoredPoint]] = []
        for p in self.points:
            if payload_pred is not None and not payload_pred(p.payload):
                continue
            scored.append((_cosine(vector, p.dense), p))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [_to_retrieved(score, p) for score, p in scored[:limit]]

    def sparse_search(
        self, sparse: dict[str, float], *, limit: int, payload_pred: Any
    ) -> list[RetrievedChunk]:
        scored: list[tuple[float, StoredPoint]] = []
        for p in self.points:
            if payload_pred is not None and not payload_pred(p.payload):
                continue
            scored.append((_sparse_score(sparse, p.sparse), p))
        scored.sort(key=lambda t: t[0], reverse=True)
        return [_to_retrieved(score, p) for score, p in scored[:limit] if score > 0]


def _to_retrieved(score: float, p: StoredPoint) -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=str(p.payload.get("chunk_id", p.point_id)),
        document_id=str(p.payload.get("document_id", "")),
        department_id=str(p.payload.get("department_id", "")),
        filename=str(p.payload.get("filename", "")),
        text=str(p.payload.get("text", "")),
        score=float(score),
        access_level=str(p.payload.get("access_level", "department")),
    )


class QdrantVectorStore:
    """Thin Qdrant wrapper for dense vectors; sparse kept in payload for hybrid fusion."""

    def __init__(self, url: str, collection: str, dims: int) -> None:
        from qdrant_client import QdrantClient
        from qdrant_client.http import models as qm

        self._qm = qm
        self._dims = dims
        self._collection = collection
        self._client = (
            QdrantClient(url=url) if not url.startswith(":memory") else QdrantClient(":memory:")
        )
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        qm = self._qm
        names = {c.name for c in self._client.get_collections().collections}
        if self._collection not in names:
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config=qm.VectorParams(size=self._dims, distance=qm.Distance.COSINE),
            )

    def upsert(self, points: list[StoredPoint]) -> None:
        qm = self._qm
        self._client.upsert(
            collection_name=self._collection,
            points=[
                qm.PointStruct(
                    id=p.point_id
                    if _is_uuid(p.point_id)
                    else str(uuid.uuid5(uuid.NAMESPACE_URL, p.point_id)),
                    vector=p.dense,
                    payload={**p.payload, "sparse": p.sparse},
                )
                for p in points
            ],
        )

    def delete_by_document(self, document_id: str) -> None:
        qm = self._qm
        self._client.delete(
            collection_name=self._collection,
            points_selector=qm.FilterSelector(
                filter=qm.Filter(
                    must=[
                        qm.FieldCondition(key="document_id", match=qm.MatchValue(value=document_id))
                    ]
                )
            ),
        )

    def dense_search(
        self, vector: list[float], *, limit: int, payload_pred: Any
    ) -> list[RetrievedChunk]:
        hits = self._client.search(
            collection_name=self._collection,
            query_vector=vector,
            limit=max(limit * 3, limit),
        )
        out: list[RetrievedChunk] = []
        for h in hits:
            payload = h.payload or {}
            if payload_pred is not None and not payload_pred(payload):
                continue
            out.append(
                RetrievedChunk(
                    chunk_id=str(payload.get("chunk_id", h.id)),
                    document_id=str(payload.get("document_id", "")),
                    department_id=str(payload.get("department_id", "")),
                    filename=str(payload.get("filename", "")),
                    text=str(payload.get("text", "")),
                    score=float(h.score or 0.0),
                    access_level=str(payload.get("access_level", "department")),
                )
            )
            if len(out) >= limit:
                break
        return out

    def sparse_search(
        self, sparse: dict[str, float], *, limit: int, payload_pred: Any
    ) -> list[RetrievedChunk]:
        # Scroll all payloads and score sparse locally (fine for Phase 4 corpus size).
        records, _ = self._client.scroll(
            collection_name=self._collection, limit=10_000, with_payload=True
        )
        scored: list[RetrievedChunk] = []
        for rec in records:
            payload = rec.payload or {}
            if payload_pred is not None and not payload_pred(payload):
                continue
            doc_sparse = payload.get("sparse") or {}
            if not isinstance(doc_sparse, dict):
                continue
            score = _sparse_score(sparse, {str(k): float(v) for k, v in doc_sparse.items()})
            if score <= 0:
                continue
            scored.append(
                RetrievedChunk(
                    chunk_id=str(payload.get("chunk_id", rec.id)),
                    document_id=str(payload.get("document_id", "")),
                    department_id=str(payload.get("department_id", "")),
                    filename=str(payload.get("filename", "")),
                    text=str(payload.get("text", "")),
                    score=float(score),
                    access_level=str(payload.get("access_level", "department")),
                )
            )
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:limit]


def _is_uuid(value: str) -> bool:
    try:
        uuid.UUID(value)
        return True
    except ValueError:
        return False


def build_point(chunk: ChunkRecord, dense: list[float]) -> StoredPoint:
    return StoredPoint(
        point_id=chunk.chunk_id,
        dense=dense,
        sparse=sparse_embed(chunk.text),
        payload={
            "chunk_id": chunk.chunk_id,
            "document_id": chunk.document_id,
            "department_id": chunk.department_id,
            "filename": chunk.filename,
            "text": chunk.text,
            "access_level": chunk.access_level,
            "allowed_roles": list(chunk.allowed_roles),
            "version": chunk.version,
        },
    )


def create_vector_store(
    url: str, collection: str, dims: int
) -> InMemoryVectorStore | QdrantVectorStore:
    if url.strip() in {":memory:", "memory", ""}:
        return InMemoryVectorStore()
    return QdrantVectorStore(url=url, collection=collection, dims=dims)
