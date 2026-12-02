"""Daily vs weekly reconciliation runs (weekly applies the GHIPSS success-only rule).

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-06
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_runs",
        sa.Column("run_type", sa.String(length=8), nullable=False, server_default="daily"),
    )


def downgrade() -> None:
    op.drop_column("reconciliation_runs", "run_type")
