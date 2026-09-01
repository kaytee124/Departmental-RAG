"""Finance stub agent (Phase 1 hello-world only)."""

from app.agents.base import Agent
from app.core.constants import Department


class FinanceAgent(Agent):
    name = "Finance Agent"
    system_prompt = (
        "You are the Finance Agent for [Company]. (Phase 1 stub — real prompt defined in Phase 4.)"
    )

    def department_key(self) -> str:
        return Department.FINANCE.value
