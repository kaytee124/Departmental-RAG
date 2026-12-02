"""ORM model registry for Alembic and imports."""

from app.models.assistant import AssistantConversation, AssistantMessage
from app.models.department import Department
from app.models.permission import Permission
from app.models.rag_chunk import RagChunk
from app.models.rag_document import RagDocument
from app.models.reconciliation import ReconciliationFile, ReconciliationRun
from app.models.role import Role
from app.models.role_permission import RolePermission
from app.models.user import User

__all__ = [
    "AssistantConversation",
    "AssistantMessage",
    "Department",
    "Permission",
    "RagChunk",
    "RagDocument",
    "ReconciliationFile",
    "ReconciliationRun",
    "Role",
    "RolePermission",
    "User",
]
