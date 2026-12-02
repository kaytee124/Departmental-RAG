"""Persist individual flag records per reconciliation run (Phase 5 Layer 2 context).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("reconciliation_runs", sa.Column("flags", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("reconciliation_runs", "flags")
