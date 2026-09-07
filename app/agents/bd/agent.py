"""Business Development agent — Phase 4 RAG-backed."""

from app.agents.rag_agent import RAGAgent
from app.core.constants import Department


class BDAgent(RAGAgent):
    name = "BD Agent"
    system_prompt = (
        "You are the Business Development Agent. Answer BD process, partnership, and "
        "go-to-market questions using only the retrieved knowledge context. Cite sources. "
        "If the context is insufficient, say you do not know."
    )

    def department_key(self) -> str:
        return Department.BD.value
