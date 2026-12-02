"""Search options: the reranker, embedding prompts and what is embedded with a chunk.

No model is loaded: ``sentence_transformers`` is replaced by a stand-in that
records what it was asked to do.
"""

from __future__ import annotations

import sys
import types

import pytest
from app.core.config import Settings
from app.rag.ingestion.chunker import TextChunk
from app.rag.ingestion.embedder import HashEmbedder, LocalSentenceTransformerProvider
from app.rag.ingestion.indexer import (
    KnowledgeIndexer,
    document_title,
    embedder_identity,
    embedding_text,
)
from app.rag.retrieval.hybrid import HybridRetriever, rerank
from app.rag.retrieval.reranker import (
    CrossEncoderReranker,
    LexicalReranker,
    get_reranker,
)
from app.rag.schemas import RetrievedChunk
from app.rag.store import InMemoryVectorStore


def chunk(chunk_id: str, text: str, score: float = 0.0) -> RetrievedChunk:
    return RetrievedChunk(chunk_id, "doc", "hr", "policy.pdf", text, score, page=1)


class FakeModel:
    """Stands in for SentenceTransformer and CrossEncoder."""

    prompts: dict[str, str] = {}
    pair_scores: dict[str, float] = {}

    def __init__(self, name: str, **_kwargs) -> None:
        self.name = name
        self.calls: list[tuple[str, list]] = []

    def get_sentence_embedding_dimension(self) -> int:
        return 3

    def _vectors(self, how: str, texts: list[str], **_options):
        import numpy as np

        self.calls.append((how, list(texts)))
        return np.array([[float(len(text)), 1.0, 0.0] for text in texts])

    def encode(self, texts, **options):
        return self._vectors("encode", texts, **options)

    def encode_query(self, texts, **options):
        return self._vectors("encode_query", texts, **options)

    def encode_document(self, texts, **options):
        return self._vectors("encode_document", texts, **options)

    def predict(self, pairs, **options):
        import torch

        self.calls.append(("predict", list(pairs)))
        assert isinstance(options["activation_fn"], torch.nn.Identity)
        return torch.tensor([self.pair_scores.get(passage, -5.0) for _query, passage in pairs])


@pytest.fixture
def fake_models(monkeypatch) -> type[FakeModel]:
    module = types.ModuleType("sentence_transformers")
    module.SentenceTransformer = FakeModel
    module.CrossEncoder = FakeModel
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)
    monkeypatch.setattr(FakeModel, "prompts", {})
    monkeypatch.setattr(FakeModel, "pair_scores", {})
    return FakeModel


# ---- reranker -----------------------------------------------------------------------


def test_lexical_reranker_prefers_shared_words_and_is_the_default() -> None:
    candidates = [
        chunk("a", "Completely unrelated text about lunch.", 0.03),
        chunk("b", "Annual leave is 21 days for every employee.", 0.01),
    ]

    ranked = LexicalReranker().rerank("How many days of annual leave?", candidates, top_k=1)

    assert [c.chunk_id for c in ranked] == ["b"]
    assert rerank("How many days of annual leave?", candidates, top_k=1) == ranked
    assert isinstance(get_reranker(Settings()), LexicalReranker)
    retriever = HybridRetriever(InMemoryVectorStore(), HashEmbedder())
    assert isinstance(retriever._reranker, LexicalReranker)


def test_cross_encoder_reranker_orders_by_the_models_score(fake_models) -> None:
    fake_models.pair_scores = {"the answer": 4.0, "close": 0.0, "far": -4.0}
    reranker = CrossEncoderReranker("some/reranker", max_candidates=3)
    candidates = [chunk("far", "far"), chunk("close", "close"), chunk("yes", "the answer")]

    ranked = reranker.rerank("question?", [*candidates, chunk("unread", "the answer")], top_k=2)

    assert [c.chunk_id for c in ranked] == ["yes", "close"]
    assert ranked[0].score == pytest.approx(0.982, abs=0.001)  # sigmoid(4)
    assert ranked[1].score == pytest.approx(0.5)
    asked = reranker._model.calls[0][1]
    assert asked == [("question?", "far"), ("question?", "close"), ("question?", "the answer")]
    assert candidates[2].score == 0.0  # the candidates themselves are not changed
    assert reranker.rerank("question?", [], top_k=5) == []


def test_reranker_settings(fake_models) -> None:
    settings = Settings(
        rag_reranker_mode="cross_encoder", rag_reranker_model="m/x", rag_rerank_candidates=20
    )
    reranker = get_reranker(settings)

    assert isinstance(reranker, CrossEncoderReranker)
    assert (reranker.model_name, reranker.max_candidates) == ("m/x", 20)


def test_the_cross_encoder_is_loaded_at_the_first_search_and_only_once(monkeypatch) -> None:
    """Building the service must not need the model: the indexing script builds it too."""
    loaded: list[str] = []

    class Counting(FakeModel):
        def __init__(self, name: str, **kwargs) -> None:
            super().__init__(name, **kwargs)
            loaded.append(name)

    module = types.ModuleType("sentence_transformers")
    module.CrossEncoder = Counting
    monkeypatch.setitem(sys.modules, "sentence_transformers", module)

    reranker = get_reranker(Settings(rag_reranker_mode="cross_encoder", rag_reranker_model="m/x"))
    assert loaded == []
    reranker.rerank("question?", [chunk("a", "text")], top_k=1)
    reranker.rerank("question?", [chunk("a", "text")], top_k=1)
    assert loaded == ["m/x"]


def test_sentence_transformer_tries_local_files_then_falls_back(fake_models, monkeypatch) -> None:
    attempts: list[dict] = []

    class Tracking(FakeModel):
        def __init__(self, name: str, **kwargs) -> None:
            attempts.append(dict(kwargs))
            if kwargs.get("local_files_only"):
                raise OSError("cache miss")
            super().__init__(name, **kwargs)

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        types.SimpleNamespace(SentenceTransformer=Tracking, CrossEncoder=FakeModel),
    )
    provider = LocalSentenceTransformerProvider("plain/model")
    assert provider.dims == 3
    assert attempts[0].get("local_files_only") is True
    assert attempts[1] == {}  # online fallback


def test_cross_encoder_tries_local_files_then_falls_back(fake_models, monkeypatch) -> None:
    attempts: list[dict] = []

    class Tracking(FakeModel):
        def __init__(self, name: str, **kwargs) -> None:
            attempts.append(dict(kwargs))
            if kwargs.get("local_files_only"):
                raise OSError("cache miss")
            super().__init__(name, **kwargs)

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        types.SimpleNamespace(SentenceTransformer=FakeModel, CrossEncoder=Tracking),
    )
    reranker = CrossEncoderReranker("m/x")
    reranker.rerank("q", [chunk("a", "text")], top_k=1)
    assert attempts[0].get("local_files_only") is True
    assert attempts[1] == {}


def test_the_retriever_hands_the_merged_candidates_to_its_reranker() -> None:
    seen: dict[str, object] = {}

    class Recording:
        def rerank(self, query, candidates, *, top_k):
            seen.update(query=query, count=len(candidates), top_k=top_k)
            return candidates[:top_k]

    class Store:
        def dense_search(self, vector, *, limit, auth):
            return [chunk(f"d{i}", f"dense {i}", 0.9) for i in range(limit)]

        def sparse_search(self, query, *, limit, auth):
            return [chunk("d0", "dense 0", 0.5), chunk("s1", "sparse 1", 0.4)][:limit]

    retriever = HybridRetriever(
        Store(), HashEmbedder(), dense_top_k=4, sparse_top_k=2, rerank_top_k=3, reranker=Recording()
    )

    hits = retriever.retrieve("leave", auth=None)

    assert seen == {"query": "leave", "count": 5, "top_k": 3}  # d0 counted once
    assert hits.chunks[0].chunk_id == "d0"  # in both lists, so first after fusion
    assert hits.query_embedding  # dense vector reused by relevance filter


# ---- embedding prompts --------------------------------------------------------------


def test_a_model_without_prompts_embeds_questions_and_passages_alike(fake_models) -> None:
    provider = LocalSentenceTransformerProvider("plain/model")

    provider.embed("a question")
    provider.embed_many(["a passage"])

    assert provider._model.calls == [("encode", ["a question"]), ("encode", ["a passage"])]
    assert provider.identity == "plain/model:3"
    assert embedder_identity(provider) == "plain/model:3"  # as before prompts existed


def test_explicit_prefixes_go_in_front_of_questions_and_passages(fake_models) -> None:
    fake_models.prompts = {"query": "model's own: "}
    provider = LocalSentenceTransformerProvider(
        "bge/small", query_prefix="Represent this sentence: ", passage_prefix="passage: "
    )

    provider.embed("how long?")
    provider.embed_many(["30 days", "60 days"])

    assert provider._model.calls == [
        ("encode", ["Represent this sentence: how long?"]),
        ("encode", ["passage: 30 days", "passage: 60 days"]),
    ]  # the explicit prefix wins; the model's own prompt is not added on top
    assert provider.identity.startswith("bge/small:3:prefix-")
    assert provider.identity != LocalSentenceTransformerProvider("bge/small").identity
    assert provider.embed_many([]) == []


def test_a_models_own_prompts_are_used_when_no_prefix_is_given(fake_models) -> None:
    fake_models.prompts = {"query": "query: ", "document": "passage: "}
    provider = LocalSentenceTransformerProvider("arctic/s")

    provider.embed("how long?")
    provider.embed_many(["30 days"])

    assert provider._model.calls == [
        ("encode_query", ["how long?"]),
        ("encode_document", ["30 days"]),
    ]


def test_prefix_settings_reach_the_provider(fake_models) -> None:
    from app.rag.ingestion.embedder import get_embedding_provider

    settings = Settings(
        rag_embedder_mode="sentence_transformers",  # the test environment defaults to "hash"
        rag_st_model="m",
        rag_st_query_prefix="Q: ",
        rag_st_passage_prefix="P: ",
    )
    provider = get_embedding_provider(settings)
    provider.embed("x")

    assert provider._model.calls == [("encode", ["Q: x"])]


# ---- what is embedded with a chunk --------------------------------------------------


def test_embedding_text_puts_title_and_headings_in_front() -> None:
    piece = TextChunk("The limit is 30 days.", page=4, section="3. Leave > 3.2 Carry over")

    assert document_title("leave_policy-2025.pdf") == "leave policy 2025"
    assert embedding_text(piece, "leave_policy-2025.pdf") == (
        "leave policy 2025 > 3. Leave > 3.2 Carry over\n\nThe limit is 30 days."
    )
    assert embedding_text(TextChunk("Text."), "notes.md") == "notes\n\nText."


def test_embed_context_changes_the_fingerprint_only_when_it_is_on() -> None:
    plain = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder())
    same = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(), embed_context=False)
    with_context = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(), embed_context=True)

    assert plain.fingerprint("pypdf") == same.fingerprint("pypdf")
    assert plain.fingerprint("pypdf") != with_context.fingerprint("pypdf")


def test_with_embed_context_the_vector_sees_the_heading_and_the_stored_text_does_not(
    tmp_path,
) -> None:
    class Recording(HashEmbedder):
        def __init__(self) -> None:
            super().__init__()
            self.embedded: list[str] = []

        def embed_many(self, texts: list[str]) -> list[list[float]]:
            self.embedded += texts
            return super().embed_many(texts)

    folder = tmp_path / "hr" / "Knowledge"
    folder.mkdir(parents=True)
    (folder / "leave_policy.md").write_text(
        "# Leave\n\n## Carry over\n\nThe limit is 30 days.\n", encoding="utf-8"
    )
    embedder, store = Recording(), InMemoryVectorStore()

    stats = KnowledgeIndexer(store, embedder, embed_context=True).index_department(tmp_path, "hr")

    assert stats["indexed"] == 1
    assert any(
        text.startswith("leave policy > Leave > Carry over\n\n") for text in embedder.embedded
    )
    stored = [point.payload["text"] for point in store.points]
    assert all("leave policy >" not in text for text in stored)
    assert any("The limit is 30 days." in text for text in stored)


# ---- tables without their padding ---------------------------------------------------


def test_compact_tables_changes_the_fingerprint_only_when_it_is_on() -> None:
    plain = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder())
    same = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(), compact_tables=False)
    compact = KnowledgeIndexer(InMemoryVectorStore(), HashEmbedder(), compact_tables=True)

    assert plain.fingerprint("pypdf") == same.fingerprint("pypdf")
    assert plain.fingerprint("pypdf") != compact.fingerprint("pypdf")


def test_with_compact_tables_the_stored_table_has_no_padding(tmp_path) -> None:
    folder = tmp_path / "hr" / "Knowledge"
    folder.mkdir(parents=True)
    table = (
        "| Grade       | Days of leave      |\n"
        "|-------------|--------------------|\n"
        "| Officer     | 21                 |\n"
    )
    (folder / "leave_policy.md").write_text(f"# Leave\n\n{table}", encoding="utf-8")
    padded, compact = InMemoryVectorStore(), InMemoryVectorStore()

    KnowledgeIndexer(padded, HashEmbedder()).index_department(tmp_path, "hr")
    KnowledgeIndexer(compact, HashEmbedder(), compact_tables=True).index_department(tmp_path, "hr")

    assert "| Officer     | 21                 |" in padded.points[0].payload["text"]
    assert (
        compact.points[0]
        .payload["text"]
        .endswith("| Grade | Days of leave |\n|---|---|\n| Officer | 21 |")
    )
