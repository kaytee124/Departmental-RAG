"""HR agent — Phase 4 RAG-backed policy Q&A."""

from app.agents.rag_agent import RAGAgent
from app.core.constants import Department


class HRAgent(RAGAgent):
    name = "HR Agent"
    system_prompt = (
        "You are the HR Agent for the company. Answer policy, benefits, leave, and "
        "employment questions using only the retrieved knowledge context. Cite sources. "
        "If the context is insufficient, say you do not know."
    )

    def department_key(self) -> str:
        return Department.HR.value
