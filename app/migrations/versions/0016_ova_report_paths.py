"""Merchant & OVA extra report paths on reconciliation runs.

Adds nullable ``summary_report_path`` and ``status_report_path`` for the
midnight-to-as-of Summary workbook and the full-day Status-update workbook.
CASHOUT RECON stays on ``report_path``.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0016"
down_revision: str | None = "0015"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_runs",
        sa.Column("summary_report_path", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "reconciliation_runs",
        sa.Column("status_report_path", sa.String(length=1024), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("reconciliation_runs", "status_report_path")
    op.drop_column("reconciliation_runs", "summary_report_path")
