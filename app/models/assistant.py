"""Assistant conversation + message ORM models (server-side chat history).

A conversation belongs to one user and is scoped to one department. Each user
message gets at most one *completed* assistant reply; a failed pipeline leaves a
``status="failed"`` reply behind so the client can offer **Retry** without the
user retyping anything (``POST .../messages/{id}/retry`` replays ``request``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base

CONTEXT_RUN = "run"
CONTEXT_DOC = "doc"

ROLE_USER = "user"
ROLE_ASSISTANT = "assistant"

MESSAGE_COMPLETED = "completed"
MESSAGE_FAILED = "failed"


class AssistantConversation(Base):
    __tablename__ = "assistant_conversations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Department key the answers are scoped to (e.g. "hr", "revenue_assurance").
    department: Mapped[str | None] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    # "run" | "doc" | None
    context_type: Mapped[str | None] = mapped_column(String(8), nullable=True)
    context: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    messages: Mapped[list[AssistantMessage]] = relationship(
        back_populates="conversation",
        cascade="all, delete-orphan",
        order_by="AssistantMessage.id",
    )


class AssistantMessage(Base):
    __tablename__ = "assistant_messages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("assistant_conversations.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "user" | "assistant"
    content: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    # "completed" | "failed"
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default=MESSAGE_COMPLETED, server_default=MESSAGE_COMPLETED
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    reply_to_id: Mapped[int | None] = mapped_column(
        ForeignKey("assistant_messages.id", ondelete="SET NULL"), nullable=True, index=True
    )
    request: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    response: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    conversation: Mapped[AssistantConversation] = relationship(back_populates="messages")
