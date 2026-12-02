"""RAG index fingerprint.

``rag_documents.index_fingerprint`` records which pipeline produced a document's
chunks (PDF engine, chunk settings, embedding model). The indexer skips a file
only when both its content hash and this fingerprint are unchanged. Existing rows
keep NULL, so the next indexing run re-chunks them once.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "rag_documents",
        sa.Column("index_fingerprint", sa.String(length=64), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rag_documents", "index_fingerprint")
