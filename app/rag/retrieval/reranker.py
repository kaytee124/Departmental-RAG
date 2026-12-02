"""Put the fused candidates in their final order.

Vector search and keyword search each return a list of candidate passages; the
retriever merges the two lists and then asks a reranker which passages answer
the question best.

``lexical``        counts the words a passage shares with the question. It needs
                   no model, so it is what CI and offline runs use.
``cross_encoder``  a small model reads the question together with each passage
                   and scores how well the passage answers it. It sees both
                   texts at once, which an embedding cannot. On a 194-page
                   policy test set it put the right page among the five
                   results more often than the word count did; on 10,000
                   generated pages that read almost alike, the word count
                   over wider candidate lists did better. Its time grows with
                   the number of candidates it reads
                   (LOCAL_DOCUMENT_INTELLIGENCE.md has the figures).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Protocol, runtime_checkable

from app.core.config import Settings
from app.rag.ingestion.embedder import sparse_embed
from app.rag.schemas import RetrievedChunk


@runtime_checkable
class Reranker(Protocol):
    def rerank(
        self, query: str, candidates: list[RetrievedChunk], *, top_k: int
    ) -> list[RetrievedChunk]:
        """The ``top_k`` best of ``candidates`` for ``query``, best first."""


def lexical_rerank(
    query: str, candidates: list[RetrievedChunk], *, top_k: int
) -> list[RetrievedChunk]:
    """Order by the number of question words in the passage, then by the fused score."""
    q_tokens = set(sparse_embed(query).keys())
    if not q_tokens:
        return candidates[:top_k]

    def score(chunk: RetrievedChunk) -> float:
        c_tokens = set(sparse_embed(chunk.text).keys())
        overlap = len(q_tokens & c_tokens)
        return overlap + chunk.score

    ranked = sorted(candidates, key=score, reverse=True)
    return ranked[:top_k]


class LexicalReranker:
    def rerank(
        self, query: str, candidates: list[RetrievedChunk], *, top_k: int
    ) -> list[RetrievedChunk]:
        return lexical_rerank(query, candidates, top_k=top_k)


class CrossEncoderReranker:
    """Scores (question, passage) pairs with a local sentence-transformers cross-encoder.

    The returned chunks carry the model's score in ``score``: a number between 0
    and 1, higher for a passage that answers the question. Only the first
    ``max_candidates`` of the fused list are read, which bounds the time one
    search takes.

    The model is loaded at the first search, not when the service is built: a
    process that only indexes documents never needs it.
    """

    def __init__(self, model_name: str, *, max_candidates: int = 20, batch_size: int = 16) -> None:
        self.model_name = model_name
        self.max_candidates = max(1, max_candidates)
        self.batch_size = batch_size
        self._loaded: Any = None

    @property
    def _model(self) -> Any:
        if self._loaded is None:
            from sentence_transformers import CrossEncoder

            # Prefer the local HF cache; fall back to Hub on first-ever download.
            try:
                self._loaded = CrossEncoder(self.model_name, local_files_only=True)
            except Exception:  # noqa: BLE001 — cache miss or older ST without the kwarg
                self._loaded = CrossEncoder(self.model_name)
        return self._loaded

    def scores(self, query: str, passages: list[str]) -> list[float]:
        import torch

        if not passages:
            return []
        raw = self._model.predict(
            [(query, passage) for passage in passages],
            batch_size=self.batch_size,
            show_progress_bar=False,
            convert_to_tensor=True,
            activation_fn=torch.nn.Identity(),
        )
        # One logit per pair; the sigmoid puts every model on the same 0..1 scale.
        return [float(value) for value in torch.sigmoid(raw.float().reshape(-1)).tolist()]

    def rerank(
        self, query: str, candidates: list[RetrievedChunk], *, top_k: int
    ) -> list[RetrievedChunk]:
        pool = candidates[: self.max_candidates]
        scored = zip(pool, self.scores(query, [chunk.text for chunk in pool]), strict=True)
        ranked = sorted(scored, key=lambda pair: pair[1], reverse=True)
        return [replace(chunk, score=score) for chunk, score in ranked[:top_k]]


def get_reranker(settings: Settings) -> Reranker:
    mode = settings.rag_reranker_mode
    if mode == "lexical":
        return LexicalReranker()
    if mode == "cross_encoder":
        return CrossEncoderReranker(
            settings.rag_reranker_model, max_candidates=settings.rag_rerank_candidates
        )
    raise ValueError(f"Unsupported RAG_RERANKER_MODE={mode!r}; use 'lexical' or 'cross_encoder'")
