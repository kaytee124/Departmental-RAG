"""Revenue Assurance stub agent (Phase 1 hello-world only)."""

from app.agents.base import Agent
from app.core.constants import Department


class RevenueAssuranceAgent(Agent):
    name = "Revenue Assurance Agent"
    system_prompt = (
        "You are the Revenue Assurance Agent for [Company]. "
        "(Phase 1 stub — real prompt defined in a later phase.)"
    )

    def department_key(self) -> str:
        return Department.REVENUE_ASSURANCE.value
