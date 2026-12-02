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
    """Local neural embeddings via sentence-transformers (privacy-first, no API).

    ``embed`` is for a question, ``embed_many`` for passages. Many retrieval
    models are trained to see the two differently: with an instruction in front
    of the question (BGE, Arctic), or with separate prompts stored in the model.
    ``query_prefix`` and ``passage_prefix`` put a fixed text in front of each;
    when neither is given and the model brings its own ``query`` or ``document``
    prompt, that prompt is used. A model without either (all-MiniLM-L6-v2) embeds
    both kinds of text the same way, as before.
    """

    def __init__(
        self,
        model_name: str = "sentence-transformers/all-MiniLM-L6-v2",
        *,
        query_prefix: str = "",
        passage_prefix: str = "",
    ) -> None:
        from sentence_transformers import SentenceTransformer

        self._model_name = model_name
        # Prefer the local HF cache so a warm laptop skips Hub HEAD chatter.
        try:
            self._model = SentenceTransformer(model_name, local_files_only=True)
        except Exception:  # noqa: BLE001 — cache miss or older ST without the kwarg
            self._model = SentenceTransformer(model_name)
        # sentence-transformers 6 renamed the method and warns about the old name.
        dimension = (
            getattr(self._model, "get_embedding_dimension", None)
            or self._model.get_sentence_embedding_dimension
        )
        self._dims = int(dimension())
        self._query_prefix = query_prefix
        self._passage_prefix = passage_prefix
        own = getattr(self._model, "prompts", None) or {}
        explicit = bool(query_prefix or passage_prefix)
        self._own_query_prompt = not explicit and bool(own.get("query"))
        self._own_passage_prompt = not explicit and bool(own.get("document"))

    @property
    def dims(self) -> int:
        return self._dims

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def identity(self) -> str:
        """Names what turns text into vectors; a change means every document is re-embedded."""
        name = f"{self._model_name}:{self._dims}"
        if self._query_prefix or self._passage_prefix:
            prefixes = f"{self._query_prefix}\x00{self._passage_prefix}".encode()
            name += f":prefix-{hashlib.sha256(prefixes).hexdigest()[:8]}"
        return name

    def embed(self, text: str) -> list[float]:
        """Embed a question."""
        return self._encode([self._query_prefix + text], own_prompt=self._own_query_prompt)[0]

    def embed_many(self, texts: list[str]) -> list[list[float]]:
        """Embed passages."""
        if not texts:
            return []
        return self._encode(
            [self._passage_prefix + text for text in texts],
            own_prompt=self._own_passage_prompt,
            passages=True,
        )

    def _encode(
        self, texts: list[str], *, own_prompt: bool, passages: bool = False
    ) -> list[list[float]]:
        encode = self._model.encode
        if own_prompt:
            encode = self._model.encode_document if passages else self._model.encode_query
        vectors = encode(texts, normalize_embeddings=True, show_progress_bar=False)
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
        return LocalSentenceTransformerProvider(
            model_name=settings.rag_st_model,
            query_prefix=settings.rag_st_query_prefix,
            passage_prefix=settings.rag_st_passage_prefix,
        )
    raise ValueError(
        f"Unsupported RAG_EMBEDDER_MODE={mode!r}; use 'sentence_transformers' or 'hash'"
    )
