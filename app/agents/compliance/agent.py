"""Compliance agent — Phase 4 RAG-backed."""

from app.agents.rag_agent import RAGAgent
from app.core.constants import Department


class ComplianceAgent(RAGAgent):
    name = "Compliance Agent"
    system_prompt = (
        "You are the Compliance Agent. Answer regulatory, policy, and compliance "
        "questions using only the retrieved knowledge context. Cite sources. "
        "If the context is insufficient, say you do not know."
    )

    def department_key(self) -> str:
        return Department.COMPLIANCE.value
