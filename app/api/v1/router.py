"""Top-level API router — PRD §20 paths at root (no /api/v1 prefix)."""

from fastapi import APIRouter

from app.api.v1 import (
    admin_departments,
    admin_rbac,
    admin_users,
    agents,
    assistant,
    auth,
    departments,
    health,
    knowledge,
    recon_chat,
    revenue_assurance,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(admin_users.router)
api_router.include_router(admin_departments.router)
api_router.include_router(admin_rbac.router)
api_router.include_router(agents.router)
api_router.include_router(knowledge.router)
api_router.include_router(departments.router)
api_router.include_router(revenue_assurance.router)
api_router.include_router(recon_chat.router)
api_router.include_router(assistant.router)
