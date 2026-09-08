"""Add pgvector extension and rag_chunks table for RAG retrieval.

Revision ID: 0008
Revises: 0007
Create Date: 2026-09-08
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        """
        CREATE TABLE rag_chunks (
            id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
            document_id     INTEGER NOT NULL
                REFERENCES rag_documents(id) ON DELETE CASCADE,
            chunk_id        TEXT NOT NULL,
            document_key    TEXT NOT NULL,
            department_id   VARCHAR(64) NOT NULL,
            access_level    VARCHAR(32) NOT NULL,
            allowed_roles   TEXT[],
            filename        TEXT NOT NULL,
            page            INTEGER,
            section         TEXT,
            content         TEXT NOT NULL,
            content_tsv     TSVECTOR GENERATED ALWAYS AS (
                to_tsvector('english', content)
            ) STORED,
            embedding       VECTOR(384) NOT NULL,
            created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT uq_rag_chunks_document_chunk UNIQUE (document_id, chunk_id)
        )
        """
    )
    op.execute("CREATE INDEX rag_chunks_tsv_idx ON rag_chunks USING GIN (content_tsv)")
    op.execute(
        "CREATE INDEX rag_chunks_dept_access_idx ON rag_chunks (department_id, access_level)"
    )
    op.execute("CREATE INDEX ix_rag_chunks_document_key ON rag_chunks (document_key)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS rag_chunks")
    op.execute("DROP EXTENSION IF EXISTS vector")
