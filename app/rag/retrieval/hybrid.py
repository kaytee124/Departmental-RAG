"""Hybrid retrieval: dense + sparse + RRF fusion + rerank."""

from __future__ import annotations

from typing import NamedTuple

from app.rag.authz.filters import RetrievalAuthContext
from app.rag.ingestion.embedder import EmbeddingProvider
from app.rag.retrieval.reranker import LexicalReranker, Reranker, lexical_rerank
from app.rag.schemas import RetrievedChunk
from app.rag.store import VectorStore


class RetrieveResult(NamedTuple):
    """Chunks plus the query vector used for dense search (reuse in relevance filter)."""

    chunks: list[RetrievedChunk]
    query_embedding: list[float]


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
                page=base.page,
                section=base.section,
            )
        )
    return out


def rerank(query: str, candidates: list[RetrievedChunk], *, top_k: int) -> list[RetrievedChunk]:
    """The lexical reranker as a function (see ``app.rag.retrieval.reranker``)."""
    return lexical_rerank(query, candidates, top_k=top_k)


class HybridRetriever:
    """Vector search and keyword search, merged, then put in order by a reranker.

    ``dense_top_k`` and ``sparse_top_k`` are how many candidates each search
    contributes; ``rerank_top_k`` is how many passages come back. Without a
    ``reranker`` the lexical one is used.
    """

    def __init__(
        self,
        store: VectorStore,
        embedder: EmbeddingProvider,
        *,
        dense_top_k: int = 8,
        sparse_top_k: int = 8,
        rerank_top_k: int = 5,
        reranker: Reranker | None = None,
    ) -> None:
        self._store = store
        self._embedder = embedder
        self._reranker = reranker or LexicalReranker()
        self.dense_top_k = dense_top_k
        self.sparse_top_k = sparse_top_k
        self.rerank_top_k = rerank_top_k

    def retrieve(
        self,
        query: str,
        auth: RetrievalAuthContext,
        *,
        top_k: int | None = None,
    ) -> RetrieveResult:
        dense_vec = self._embedder.embed(query)
        dense_hits = self._store.dense_search(dense_vec, limit=self.dense_top_k, auth=auth)
        sparse_hits = self._store.sparse_search(query, limit=self.sparse_top_k, auth=auth)
        fused = rrf_fuse(dense_hits, sparse_hits)
        limit = top_k if top_k is not None else self.rerank_top_k
        chunks = self._reranker.rerank(query, fused, top_k=limit)
        return RetrieveResult(chunks=chunks, query_embedding=dense_vec)
