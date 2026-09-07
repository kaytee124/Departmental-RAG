"""RAGService — knowledge layer with Search Mode (no LLM) and Ask Mode (optional LLM)."""

from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path

from app.core.config import Settings, get_settings
from app.integrations.claude.client import ClaudeClient, get_claude_client
from app.rag.authz.filters import RetrievalAuthContext
from app.rag.ingestion.embedder import EmbeddingProvider, get_embedding_provider
from app.rag.ingestion.indexer import KnowledgeIndexer, ensure_knowledge_tree
from app.rag.retrieval.hybrid import HybridRetriever
from app.rag.schemas import RAGAnswer, SearchHit, SearchResult, SourceRef
from app.rag.scope import OutOfScopeQueryError, cosine, passes_relevance, validate_query_scope
from app.rag.store import VectorStore, create_vector_store

logger = logging.getLogger("app.rag")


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
    ) -> None:
        self.store = store
        self.embedder = embedder
        self.retriever = retriever
        self.claude = claude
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
        chunks = self.retriever.retrieve(query, auth, top_k=top_k)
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
            for c in chunks
        ]
        hits = self._filter_relevant(query, hits)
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
    ) -> RAGAnswer:
        """Ask Mode — retrieve then optionally synthesize with Claude."""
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
            _ = claude_mocked
            return RAGAnswer(
                answer=exc.message,
                sources=[],
                model="scope-guard",
                stop_reason="out_of_scope",
                confidence=0.0,
            )

        sources = [SourceRef(source=h.filename, snippet=h.content[:240]) for h in found.results]

        if not found.results:
            _ = claude_mocked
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
            f"You are the {department_id} department assistant. "
            "Answer using only the retrieved company documents. "
            "If the documents do not contain enough information, say so. "
            "Do not invent company policy. Cite sources by filename."
        )
        user_message = (
            f"Question: {query}\n\n"
            f"Retrieved context:\n{context}\n\n"
            "Answer using only the context above."
        )
        claude_response = self.claude.generate(prompt, user_message, department=department_id)
        _ = claude_mocked
        return RAGAnswer(
            answer=claude_response.text(),
            sources=sources,
            model=claude_response.model,
            stop_reason=claude_response.stop_reason,
            confidence=1.0,
        )

    def index_department(self, department_id: str, *, db=None) -> dict[str, int]:
        ensure_knowledge_tree(self.documents_root)
        return self.indexer.index_department(self.documents_root, department_id, db=db)

    def _filter_relevant(self, query: str, hits: list[SearchHit]) -> list[SearchHit]:
        if not hits:
            return []
        q_vec = self.embedder.embed(query)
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


def _format_hits(hits: list[SearchHit]) -> str:
    parts = []
    for i, h in enumerate(hits, start=1):
        parts.append(f"[{i}] ({h.filename}) {h.content}")
    return "\n\n".join(parts)


def build_rag_service(
    settings: Settings | None = None,
    claude: ClaudeClient | None = None,
) -> RAGService:
    settings = settings or get_settings()
    claude = claude or get_claude_client(settings.claude_client_mode)
    embedder = get_embedding_provider(settings)
    store = create_vector_store(
        settings.rag_qdrant_url,
        settings.rag_collection_name,
        embedder.dims,
    )
    retriever = HybridRetriever(
        store,
        embedder,
        dense_top_k=settings.rag_dense_top_k,
        sparse_top_k=settings.rag_sparse_top_k,
        rerank_top_k=settings.rag_rerank_top_k,
    )
    indexer = KnowledgeIndexer(
        store,
        embedder,
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
    )
    root = Path(settings.rag_documents_root)
    ensure_knowledge_tree(root)
    return RAGService(
        store=store,
        embedder=embedder,
        retriever=retriever,
        claude=claude,
        documents_root=root,
        indexer=indexer,
        min_relevance_score=settings.rag_min_relevance_score,
    )


@lru_cache
def get_rag_service() -> RAGService:
    return build_rag_service()
