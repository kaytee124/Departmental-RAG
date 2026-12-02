"""RAGService — knowledge layer with Search Mode (no LLM) and Ask Mode (optional LLM)."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal

from app.core.config import Settings, get_settings
from app.integrations.claude.client import ClaudeClient, get_claude_client
from app.integrations.llm.ollama import OllamaClient, get_ollama_client
from app.rag.authz.filters import RetrievalAuthContext
from app.rag.catalog import (
    format_catalog_answer,
    is_catalog_query,
    list_department_documents,
)
from app.rag.ingestion.chunker import FIGURE_LABEL_START
from app.rag.ingestion.embedder import EmbeddingProvider, get_embedding_provider
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.retrieval.reranker import get_reranker
from app.rag.schemas import RAGAnswer, SearchHit, SearchResult, SourceRef
from app.rag.scope import OutOfScopeQueryError, cosine, passes_relevance, validate_query_scope
from app.rag.store import VectorStore, create_vector_store

logger = logging.getLogger("app.rag")

AskLlm = Literal["ollama", "claude"]

# Added to the Ask prompt when one of the retrieved passages is a figure description
# (see the chunker): the model is told what such a passage is, and to say so.
FIGURE_NOTE = (
    'A passage that begins "Figure (described from the image by ...)" is a vision model\'s '
    "reading of a chart or a diagram in the document, not the document's own words. When "
    "your answer relies on a number or a step from such a passage, say that it comes from "
    "a machine reading of the figure."
)

DEFAULT_ASK_PROMPT = (
    "Answer using only the retrieved company documents below. "
    "If the documents do not contain enough information, say so. "
    "Do not invent company policy. "
    "When comparing an external framework (for example NIST) to department policies, "
    "state clear alignments and gaps. "
    "Cite every factual claim with the source filename, and include page and section "
    'when they appear on the passage (for example: report.pdf, p. 12, section "4.2").'
)


class RAGService:
    """Standalone knowledge subsystem: retrieval required; LLM optional."""

    def __init__(
        self,
        store: VectorStore,
        embedder: EmbeddingProvider,
        retriever: HybridRetriever,
        claude: ClaudeClient,
        *,
        documents_root: Path,
        indexer: KnowledgeIndexer | None = None,
        min_relevance_score: float = 0.25,
        ollama: OllamaClient | None = None,
        ask_llm_default: AskLlm = "ollama",
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.retriever = retriever
        self.claude = claude
        self.ollama = ollama
        self.ask_llm_default = ask_llm_default
        self.documents_root = documents_root
        self.indexer = indexer or KnowledgeIndexer(store, embedder)
        self.min_relevance_score = min_relevance_score

    def search(
        self,
        *,
        user_id: int,
        department_id: str,
        query: str,
        permissions: list[str] | None = None,
        role_name: str | None = None,
        top_k: int | None = None,
    ) -> SearchResult:
        """Search Mode — semantic retrieval only; never calls an LLM."""
        validate_query_scope(department_id, query)
        auth = RetrievalAuthContext(
            user_id=user_id,
            department_id=department_id,
            permissions=tuple(permissions or []),
            role_name=role_name,
        )
        retrieved = self.retriever.retrieve(query, auth, top_k=top_k)
        hits = [
            SearchHit(
                document_id=c.document_id,
                chunk_id=c.chunk_id,
                filename=c.filename,
                content=c.text,
                score=c.score,
                department_id=c.department_id,
                page=c.page,
                section=c.section,
            )
            for c in retrieved.chunks
        ]
        hits = self._filter_relevant(query, hits, query_embedding=retrieved.query_embedding)
        return SearchResult(query=query, results=hits)

    def answer(
        self,
        *,
        user_id: int,
        department_id: str,
        query: str,
        permissions: list[str] | None = None,
        role_name: str | None = None,
        system_prompt: str | None = None,
        claude_mocked: bool = True,
        top_k: int | None = None,
        llm: AskLlm | None = None,
    ) -> RAGAnswer:
        """Ask Mode — retrieve then synthesize with Ollama (default) or Claude."""
        _ = claude_mocked
        try:
            validate_query_scope(department_id, query)
        except OutOfScopeQueryError as exc:
            return RAGAnswer(
                answer=exc.message,
                sources=[],
                model="scope-guard",
                stop_reason="out_of_scope",
                confidence=0.0,
            )

        if is_catalog_query(query):
            return self._answer_catalog(department_id, query, llm=llm)

        try:
            found = self.search(
                user_id=user_id,
                department_id=department_id,
                query=query,
                permissions=permissions,
                role_name=role_name,
                top_k=top_k,
            )
        except OutOfScopeQueryError as exc:
            return RAGAnswer(
                answer=exc.message,
                sources=[],
                model="scope-guard",
                stop_reason="out_of_scope",
                confidence=0.0,
            )

        sources = [
            SourceRef(source=h.filename, snippet=h.content[:240], page=h.page, section=h.section)
            for h in found.results
        ]

        if not found.results:
            return RAGAnswer(
                answer=(
                    "I couldn't find enough information in the available company "
                    "documents to answer this confidently."
                ),
                sources=[],
                model="retrieval-only",
                stop_reason="no_context",
                confidence=0.0,
            )

        context = _format_hits(found.results)
        prompt = system_prompt or (
            f"You are the {department_id} department assistant. {DEFAULT_ASK_PROMPT}"
        )
        if any(FIGURE_LABEL_START in hit.content for hit in found.results):
            prompt = f"{prompt} {FIGURE_NOTE}"
        user_message = (
            f"Question: {query}\n\n"
            f"Retrieved context:\n{context}\n\n"
            "Answer using only the context above. Cite filename, page, and section where given."
        )
        writer = self._writer(llm)
        response = writer.generate(prompt, user_message, department=department_id)
        return RAGAnswer(
            answer=response.text(),
            sources=sources,
            model=response.model,
            stop_reason=response.stop_reason,
            confidence=1.0,
        )

    def _answer_catalog(
        self,
        department_id: str,
        query: str,
        *,
        llm: AskLlm | None,
    ) -> RAGAnswer:
        """List Knowledge titles for inventory questions; optional title-only LLM blurb."""
        docs = self._list_catalog_documents(department_id)
        if not docs:
            return RAGAnswer(
                answer=(
                    "No indexed Knowledge documents were found for this department. "
                    "Browse the Knowledge library, or ask an admin to run: "
                    "uv run python scripts/index_rag_knowledge.py"
                ),
                sources=[],
                model="retrieval-only",
                stop_reason="no_context",
                confidence=0.0,
            )

        list_body = format_catalog_answer(department_id, docs)
        sources = [SourceRef(source=d.filename, snippet=d.title) for d in docs]
        model = "catalog"
        summary: str | None = None
        try:
            writer = self._writer(llm)
            titles = "\n".join(
                f"{i}. {d.title} ({d.filename})" for i, d in enumerate(docs, start=1)
            )
            response = writer.generate(
                (
                    f"You are the {department_id} department assistant. "
                    "Introduce these department documents in 2–3 sentences. "
                    "Use only the titles provided. Do not invent policy rules or thresholds."
                ),
                f"Question: {query}\n\nDocument titles:\n{titles}",
                department=department_id,
            )
            summary = (response.text() or "").strip() or None
            if summary:
                model = response.model
        except Exception:  # noqa: BLE001 — catalog list must still return without LLM
            logger.warning("catalog Ask LLM summary skipped", exc_info=True)

        answer = f"{summary}\n\n{list_body}" if summary else list_body
        return RAGAnswer(
            answer=answer,
            sources=sources,
            model=model,
            stop_reason="catalog",
            confidence=1.0,
        )

    def _list_catalog_documents(self, department_id: str):
        db = None
        try:
            from app.db.session import SessionLocal

            db = SessionLocal()
            return list_department_documents(department_id, self.documents_root, db=db)
        except Exception:  # noqa: BLE001 — fall back to filesystem scan
            logger.warning(
                "catalog Ask DB listing failed; using Knowledge folder",
                exc_info=True,
            )
            return list_department_documents(department_id, self.documents_root, db=None)
        finally:
            if db is not None:
                db.close()

    def _writer(self, llm: AskLlm | None) -> ClaudeClient | OllamaClient:
        choice: AskLlm = llm or self.ask_llm_default
        if choice == "ollama":
            if self.ollama is not None:
                return self.ollama
            # Unit tests often inject only Claude; fall back unless ollama was explicit.
            if llm is None:
                return self.claude
            raise RuntimeError("Ask llm=ollama was requested but no Ollama client is configured.")
        return self.claude

    def index_department(
        self, department_id: str, *, db=None, force: bool = False
    ) -> dict[str, int]:
        ensure_knowledge_tree(self.documents_root)
        return self.indexer.index_department(self.documents_root, department_id, db=db, force=force)

    def sync_department(
        self, department_id: str, *, db=None, force: bool = False
    ) -> dict[str, int]:
        """Index new/changed Knowledge files and purge rows for deleted ones."""
        ensure_knowledge_tree(self.documents_root)
        return self.indexer.sync_department(self.documents_root, department_id, db=db, force=force)

    def _filter_relevant(
        self,
        query: str,
        hits: list[SearchHit],
        *,
        query_embedding: list[float] | None = None,
    ) -> list[SearchHit]:
        if not hits:
            return []
        # Reuse the dense vector from retrieve when available (avoids a second MiniLM pass).
        q_vec = query_embedding if query_embedding is not None else self.embedder.embed(query)
        texts = [h.content for h in hits]
        t_vecs = self.embedder.embed_many(texts)
        if not passes_relevance(
            query=query,
            hit_texts=texts,
            embed_query=q_vec,
            embed_texts=t_vecs,
            min_score=self.min_relevance_score,
        ):
            return []
        # Keep hits whose embedding cosine to the query meets the threshold.
        kept: list[SearchHit] = []
        for hit, vec in zip(hits, t_vecs, strict=True):
            if cosine(q_vec, vec) >= self.min_relevance_score:
                kept.append(hit)
        return kept


def format_source_label(filename: str, page: int | None, section: str | None) -> str:
    """``report.pdf, p. 12, section "4. Finance > 4.2 Tax"``; just the filename when unknown."""
    label = filename
    if page is not None:
        label += f", p. {page}"
    if section:
        label += f', section "{section}"'
    return label


def _format_hits(hits: list[SearchHit]) -> str:
    parts = []
    for i, h in enumerate(hits, start=1):
        loc = format_source_label(h.filename, h.page, h.section)
        parts.append(f"[{i}] Source: {loc}\n{h.content}")
    return "\n\n".join(parts)


def build_rag_service(
    settings: Settings | None = None,
    claude: ClaudeClient | None = None,
    ollama: OllamaClient | None = None,
) -> RAGService:
    settings = settings or get_settings()
    claude = claude or get_claude_client(settings.claude_client_mode)
    ollama = ollama or get_ollama_client(
        base_url=settings.ollama_base_url,
        model=settings.ollama_ask_model,
        timeout_seconds=settings.ollama_ask_timeout_seconds,
    )
    embedder = get_embedding_provider(settings)
    store = create_vector_store(
        settings.rag_vector_backend,
        dims=settings.rag_embedding_dims,
        sparse_fallback=settings.rag_sparse_fallback,
    )
    retriever = HybridRetriever(
        store,
        embedder,
        dense_top_k=settings.rag_dense_top_k,
        sparse_top_k=settings.rag_sparse_top_k,
        rerank_top_k=settings.rag_rerank_top_k,
        reranker=get_reranker(settings),
    )
    indexer = KnowledgeIndexer(
        store,
        embedder,
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
        pdf_backend=settings.rag_pdf_backend,
        page_cache_dir=settings.rag_page_cache_dir,
        pdf_engine=settings.rag_pdf_engine,
        embed_context=settings.rag_embed_context,
        compact_tables=settings.rag_compact_tables,
    )
    root = Path(settings.rag_documents_root)
    ensure_knowledge_tree(root)
    return RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=claude,
        ollama=ollama,
        ask_llm_default=settings.ask_llm_default,
        documents_root=root,
        indexer=indexer,
        min_relevance_score=settings.rag_min_relevance_score,
    )


@lru_cache
def get_rag_service() -> RAGService:
    return build_rag_service()
