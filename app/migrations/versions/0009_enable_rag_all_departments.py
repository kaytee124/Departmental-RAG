"""Enable rag_enabled for all seeded departments (finance + RA).

Revision ID: 0009
Revises: 0008
Create Date: 2026-09-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE departments SET rag_enabled = true "
            "WHERE key IN ('finance', 'revenue_assurance', 'hr', 'bd', "
            "'compliance', 'audit')"
        )
    )


def downgrade() -> None:
    op.execute(
        sa.text(
            "UPDATE departments SET rag_enabled = false "
            "WHERE key IN ('finance', 'revenue_assurance')"
        )
    )
