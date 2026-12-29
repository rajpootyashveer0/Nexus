"""Create pgvector extension and document_chunks table for Phase 3 hybrid search.

Revision ID: 0003_doc_chunks_pgvector
Revises: 0002_collab_versions_comments
Create Date: 2026-12-29
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_doc_chunks_pgvector"
down_revision: str | None = "0002_collab_versions_comments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Enable pgvector and create document_chunks table with ACL and FTS indexes."""
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("CREATE EXTENSION IF NOT EXISTS vector")
        op.execute(
            """
            CREATE TABLE IF NOT EXISTS document_chunks (
                id UUID PRIMARY KEY,
                organization_id UUID NOT NULL REFERENCES organizations(id) ON DELETE CASCADE,
                workspace_id UUID NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
                page_id UUID NOT NULL REFERENCES pages(id) ON DELETE CASCADE,
                chunk_index INTEGER NOT NULL,
                heading TEXT NOT NULL DEFAULT '',
                page_title TEXT NOT NULL,
                chunk_text TEXT NOT NULL,
                acl_tags TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                embedding vector(384) NOT NULL,
                search_vector tsvector GENERATED ALWAYS AS (
                    to_tsvector(
                        'english',
                        coalesce(page_title, '') || ' ' || coalesce(chunk_text, '')
                    )
                ) STORED,
                page_version INTEGER NOT NULL DEFAULT 1,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                CONSTRAINT uq_document_chunk_page_idx UNIQUE (page_id, chunk_index)
            )
            """
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_document_chunks_acl_tags "
            "ON document_chunks USING GIN (acl_tags)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_document_chunks_search_vec "
            "ON document_chunks USING GIN (search_vector)"
        )
        op.execute(
            "CREATE INDEX IF NOT EXISTS ix_document_chunks_embedding "
            "ON document_chunks USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100)"
        )
        return

    # Fallback DDL for non-PostgreSQL dialects (e.g., SQLite test harnesses)
    op.create_table(
        "document_chunks",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("workspace_id", sa.Uuid(), nullable=False),
        sa.Column("page_id", sa.Uuid(), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("heading", sa.Text(), nullable=False, server_default=""),
        sa.Column("page_title", sa.Text(), nullable=False),
        sa.Column("chunk_text", sa.Text(), nullable=False),
        sa.Column("acl_tags", sa.JSON(), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=False),
        sa.Column("page_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("page_id", "chunk_index", name="uq_document_chunk_page_idx"),
    )


def downgrade() -> None:
    """Drop document_chunks table."""
    op.execute("DROP TABLE IF EXISTS document_chunks")
