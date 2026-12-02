"""Run heartbeat for orphan detection (status may be "queued").

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_runs",
        sa.Column("heartbeat_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_reconciliation_runs_status", "reconciliation_runs", ["status"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_reconciliation_runs_status", table_name="reconciliation_runs")
    op.drop_column("reconciliation_runs", "heartbeat_at")
