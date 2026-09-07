"""Hybrid retrieval: dense + sparse + RRF fusion + simple rerank."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from app.rag.authz.filters import RetrievalAuthContext, chunk_is_visible
from app.rag.ingestion.embedder import EmbeddingProvider, sparse_embed
from app.rag.schemas import RetrievedChunk
from app.rag.store import VectorStore


def rrf_fuse(
    dense: list[RetrievedChunk],
    sparse: list[RetrievedChunk],
    *,
    k: int = 60,
) -> list[RetrievedChunk]:
    scores: dict[str, float] = {}
    by_id: dict[str, RetrievedChunk] = {}
    for rank, chunk in enumerate(dense, start=1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        by_id[chunk.chunk_id] = chunk
    for rank, chunk in enumerate(sparse, start=1):
        scores[chunk.chunk_id] = scores.get(chunk.chunk_id, 0.0) + 1.0 / (k + rank)
        by_id[chunk.chunk_id] = chunk
    ordered = sorted(scores.items(), key=lambda t: t[1], reverse=True)
    out: list[RetrievedChunk] = []
    for chunk_id, score in ordered:
        base = by_id[chunk_id]
        out.append(
            RetrievedChunk(
                chunk_id=base.chunk_id,
                document_id=base.document_id,
                department_id=base.department_id,
                filename=base.filename,
                text=base.text,
                score=score,
                access_level=base.access_level,
            )
        )
    return out


def rerank(query: str, candidates: list[RetrievedChunk], *, top_k: int) -> list[RetrievedChunk]:
    """Lightweight lexical rerank (token overlap) — mockable interface for CI."""
    q_tokens = set(sparse_embed(query).keys())
    if not q_tokens:
        return candidates[:top_k]

    def score(chunk: RetrievedChunk) -> float:
        c_tokens = set(sparse_embed(chunk.text).keys())
        overlap = len(q_tokens & c_tokens)
        return overlap + chunk.score

    ranked = sorted(candidates, key=score, reverse=True)
    return ranked[:top_k]


class HybridRetriever:
    def __init__(
        self,
        store: VectorStore,
        embedder: EmbeddingProvider,
        *,
        dense_top_k: int = 8,
        sparse_top_k: int = 8,
        rerank_top_k: int = 5,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rerank_top_k = rerank_top_k

    def retrieve(
        self,
        query: str,
        auth: RetrievalAuthContext,
        *,
        top_k: int | None = None,
    ) -> list[RetrievedChunk]:
        pred = _payload_predicate(auth)
        dense_vec = self._embedder.embed(query)
        sparse_vec = sparse_embed(query)
        dense_hits = self._store.dense_search(dense_vec, limit=self.dense_top_k, payload_pred=pred)
        sparse_hits = self._store.sparse_search(
            sparse_vec, limit=self.sparse_top_k, payload_pred=pred
        )
        fused = rrf_fuse(dense_hits, sparse_hits)
        limit = top_k if top_k is not None else self.rerank_top_k
        return rerank(query, fused, top_k=limit)


def _payload_predicate(auth: RetrievalAuthContext) -> Callable[[dict[str, Any]], bool]:
    def _pred(payload: dict[str, Any]) -> bool:
        roles = payload.get("allowed_roles") or []
        if isinstance(roles, str):
            roles = [r.strip() for r in roles.split(",") if r.strip()]
        return chunk_is_visible(
            str(payload.get("department_id", "")),
            str(payload.get("access_level", "department")),
            tuple(roles),
            auth,
        )

    return _pred
