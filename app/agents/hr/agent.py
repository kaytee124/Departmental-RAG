"""HR stub agent (Phase 1 hello-world only)."""

from app.agents.base import Agent
from app.core.constants import Department


class HRAgent(Agent):
    name = "HR Agent"
    system_prompt = (
        "You are the HR Agent for [Company]. (Phase 1 stub — real prompt / RAG defined in Phase 7.)"
    )

    def department_key(self) -> str:
        return Department.HR.value
