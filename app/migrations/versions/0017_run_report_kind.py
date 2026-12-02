"""Exactly one workbook kind per reconciliation run.

Adds ``report_kind`` (``cashout`` | ``summary`` | ``status_update``). Existing
rows default to cashout. Matching and flags still always run; only the chosen
workbook is written.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0017"
down_revision: str | None = "0016"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_runs",
        sa.Column(
            "report_kind",
            sa.String(length=16),
            nullable=False,
            server_default="cashout",
        ),
    )


def downgrade() -> None:
    op.drop_column("reconciliation_runs", "report_kind")
