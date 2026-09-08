"""Embedding providers — local Sentence Transformers (default) + hash CI fallback."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Protocol, runtime_checkable

from app.core.config import Settings

_TOKEN = re.compile(r"[a-z0-9]+", re.I)


def tokenize(text: str) -> list[str]:
    return [t.lower() for t in _TOKEN.findall(text)]


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Converts text to dense vectors. Swap implementations without touching retrieval."""

    @property
    def dims(self) -> int: ...

    def embed(self, text: str) -> list[float]: ...

    def embed_many(self, texts: list[str]) -> list[list[float]]: ...


class HashEmbedder:
    """Bag-of-words hashing trick — CI/offline only, not for production semantic search."""

    def __init__(self, dims: int = 384) -> None:
        self._dims = dims

    @property
    def dims(self) -> int:
        return self._dims

    def embed(self, text: str) -> list[float]:
        vec = [0.0] * self._dims
        tokens = tokenize(text)
        if not tokens:
            return vec
        for tok in tokens:
            digest = hashlib.sha256(tok.encode("utf-8")).digest()
            idx = int.from_bytes(digest[:4], "big") % self._dims
            sign = 1.0 if digest[4] % 2 == 0 else -1.0
            vec[idx] += sign
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        return [self.embed(t) for t in texts]


class LocalSentenceTransformerProvider:
    """Local neural embeddings via sentence-transformers (privacy-first, no API)."""

    def __init__(self, model_name: str = "sentence-transformers/all-MiniLM-L6-v2") -> None:
        from sentence_transformers import SentenceTransformer

        self._model_name = model_name
        self._model = SentenceTransformer(model_name)
        self._dims = int(self._model.get_sentence_embedding_dimension())

    @property
    def dims(self) -> int:
        return self._dims

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed(self, text: str) -> list[float]:
        return self.embed_many([text])[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._model.encode(
            texts,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return [v.tolist() for v in vectors]


def sparse_embed(text: str) -> dict[str, float]:
    """Simple TF sparse vector for hybrid keyword retrieval."""
    counts: dict[str, float] = {}
    for tok in tokenize(text):
        counts[tok] = counts.get(tok, 0.0) + 1.0
    return counts


def get_embedding_provider(settings: Settings) -> EmbeddingProvider:
    mode = settings.rag_embedder_mode
    if mode == "hash":
        return HashEmbedder(dims=settings.rag_embedding_dims)
    if mode == "sentence_transformers":
        return LocalSentenceTransformerProvider(model_name=settings.rag_st_model)
    raise ValueError(
        f"Unsupported RAG_EMBEDDER_MODE={mode!r}; use 'sentence_transformers' or 'hash'"
    )
