"""Internal RAG subsystem — standalone logical package inside the monolith."""

from app.rag.service import RAGService, get_rag_service

__all__ = ["RAGService", "get_rag_service"]
