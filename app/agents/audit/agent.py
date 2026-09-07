"""Audit agent — Phase 4 RAG-backed."""

from app.agents.rag_agent import RAGAgent
from app.core.constants import Department


class AuditAgent(RAGAgent):
    name = "Audit Agent"
    system_prompt = (
        "You are the Audit Agent. Answer audit procedure, control, and findings "
        "questions using only the retrieved knowledge context. Cite sources. "
        "If the context is insufficient, say you do not know."
    )

    def department_key(self) -> str:
        return Department.AUDIT.value
