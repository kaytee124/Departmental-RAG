"""Server-side assistant conversations + messages (retry without retyping).

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "assistant_conversations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # Department key the answers are scoped to (e.g. "hr", "revenue_assurance").
        sa.Column("department", sa.String(length=64), nullable=True),
        sa.Column("title", sa.String(length=160), nullable=False),
        # "run" | "doc" | NULL (general department question)
        sa.Column("context_type", sa.String(length=8), nullable=True),
        # {"run_id": 42, "run_date": "2026-08-10"} or {"name": "leave_policy.md", "title": ...}
        sa.Column("context", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index("ix_assistant_conversations_user_id", "assistant_conversations", ["user_id"])

    op.create_table(
        "assistant_messages",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "conversation_id",
            sa.Integer(),
            sa.ForeignKey("assistant_conversations.id", ondelete="CASCADE"),
            nullable=False,
        ),
        # "user" | "assistant"
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("content", sa.Text(), nullable=False, server_default=""),
        # "completed" | "failed" (user messages are always completed)
        sa.Column("status", sa.String(length=16), nullable=False, server_default="completed"),
        sa.Column("error", sa.Text(), nullable=True),
        # assistant reply -> the user message it answers
        sa.Column(
            "reply_to_id",
            sa.Integer(),
            sa.ForeignKey("assistant_messages.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # What was asked (query, top_k, sample_per_type, mode, output_kind) — replayed by /retry.
        sa.Column("request", sa.JSON(), nullable=True),
        # Answer metadata (citations, model, stop_reason, output_kind, artifact, ...).
        sa.Column("response", sa.JSON(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.create_index(
        "ix_assistant_messages_conversation_id", "assistant_messages", ["conversation_id"]
    )
    op.create_index("ix_assistant_messages_reply_to_id", "assistant_messages", ["reply_to_id"])


def downgrade() -> None:
    op.drop_index("ix_assistant_messages_reply_to_id", table_name="assistant_messages")
    op.drop_index("ix_assistant_messages_conversation_id", table_name="assistant_messages")
    op.drop_table("assistant_messages")
    op.drop_index("ix_assistant_conversations_user_id", table_name="assistant_conversations")
    op.drop_table("assistant_conversations")
