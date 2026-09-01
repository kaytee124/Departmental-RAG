"""Seed fixed permission catalog (Phase 2 §4.4a).

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PERMISSIONS = [
    ("finance.read", "Read finance agent content"),
    ("finance.analyze", "Run finance analysis"),
    ("finance.generate_reports", "Generate finance reports"),
    ("finance.send_email", "Send finance-related email"),
    ("revenue_assurance.read", "Read revenue assurance agent content"),
    ("revenue_assurance.analyze", "Run revenue assurance analysis"),
    ("revenue_assurance.generate_reports", "Generate revenue assurance reports"),
    ("revenue_assurance.send_email", "Send revenue assurance email"),
    ("hr.read", "Read HR agent content"),
    ("hr.draft_documents", "Draft HR documents"),
    ("admin.users.create", "Create and manage users"),
    ("admin.roles.manage", "Create roles and grant/revoke permissions"),
]


def upgrade() -> None:
    permissions = sa.table(
        "permissions",
        sa.column("key", sa.String),
        sa.column("description", sa.Text),
    )
    op.bulk_insert(
        permissions,
        [{"key": key, "description": desc} for key, desc in PERMISSIONS],
    )


def downgrade() -> None:
    op.execute(sa.text("DELETE FROM permissions"))
