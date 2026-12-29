"""Storage writers for pgvector + optional OpenSearch + in-memory test store."""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Protocol

import asyncpg
import httpx

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ChunkRecord:
    """Indexed chunk ready for persistence."""

    id: str
    organization_id: str
    workspace_id: str
    page_id: str
    chunk_index: int
    heading: str
    page_title: str
    chunk_text: str
    acl_tags: list[str]
    embedding: list[float]
    page_version: int


class ChunkStore(Protocol):
    """Storage interface for indexed chunks."""

    async def upsert_page_chunks(self, page_id: str, chunks: list[ChunkRecord]) -> None:
        """Replace all indexed chunks for a page."""

    async def delete_page_chunks(self, page_id: str) -> None:
        """Remove all indexed chunks for an archived/deleted page."""

    async def update_page_acl_tags(self, page_id: str, acl_tags: list[str]) -> None:
        """Update ACL tags on all chunks belonging to a page."""

    async def load_page_for_reindex(self, page_id: str) -> dict[str, object] | None:
        """Load latest page text and ACL tags for an index.requested event."""


def format_pgvector(vec: list[float]) -> str:
    """Format float vector for pgvector text cast."""
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


class PostgresChunkStore:
    """AsyncPG writer for PostgreSQL `document_chunks` (pgvector + FTS) and optional OpenSearch."""

    def __init__(
        self,
        database_url: str,
        opensearch_url: str | None = None,
        opensearch_index: str = "nexus_chunks",
    ) -> None:
        self.database_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
        self.opensearch_url = opensearch_url.rstrip("/") if opensearch_url else None
        self.opensearch_index = opensearch_index
        self._pool: asyncpg.Pool | None = None

    async def connect(self) -> None:
        """Initialize asyncpg pool."""
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=5)

    async def close(self) -> None:
        """Close asyncpg pool."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def upsert_page_chunks(self, page_id: str, chunks: list[ChunkRecord]) -> None:
        """Atomically replace chunks for a page in PostgreSQL (and OpenSearch if configured)."""
        await self.connect()
        assert self._pool is not None
        page_uuid = uuid.UUID(page_id)

        async with self._pool.acquire() as conn, conn.transaction():
            await conn.execute("DELETE FROM document_chunks WHERE page_id = $1", page_uuid)
            for c in chunks:
                await conn.execute(
                    """
                    INSERT INTO document_chunks (
                        id, organization_id, workspace_id, page_id,
                        chunk_index, heading, page_title, chunk_text,
                        acl_tags, embedding, page_version, updated_at
                    ) VALUES (
                        $1, $2, $3, $4,
                        $5, $6, $7, $8,
                        $9, $10::vector, $11, now()
                    )
                    """,
                    uuid.UUID(c.id),
                    uuid.UUID(c.organization_id),
                    uuid.UUID(c.workspace_id),
                    page_uuid,
                    c.chunk_index,
                    c.heading,
                    c.page_title,
                    c.chunk_text,
                    c.acl_tags,
                    format_pgvector(c.embedding),
                    c.page_version,
                )

        if self.opensearch_url:
            await self._sync_opensearch_upsert(page_id, chunks)

    async def delete_page_chunks(self, page_id: str) -> None:
        """Delete chunks for an archived page."""
        await self.connect()
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute("DELETE FROM document_chunks WHERE page_id = $1", uuid.UUID(page_id))

        if self.opensearch_url:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.opensearch_url}/{self.opensearch_index}/_delete_by_query",
                    json={"query": {"term": {"page_id": page_id}}},
                )

    async def update_page_acl_tags(self, page_id: str, acl_tags: list[str]) -> None:
        """Update ACL tags across all existing chunks of a page."""
        await self.connect()
        assert self._pool is not None
        async with self._pool.acquire() as conn:
            await conn.execute(
                "UPDATE document_chunks SET acl_tags = $2, updated_at = now() WHERE page_id = $1",
                uuid.UUID(page_id),
                acl_tags,
            )

        if self.opensearch_url:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.opensearch_url}/{self.opensearch_index}/_update_by_query",
                    json={
                        "script": {
                            "source": "ctx._source.acl_tags = params.tags",
                            "params": {"tags": acl_tags},
                        },
                        "query": {"term": {"page_id": page_id}},
                    },
                )

    async def load_page_for_reindex(self, page_id: str) -> dict[str, object] | None:
        """Fetch page metadata, content_text, and ACL tags directly from PostgreSQL."""
        await self.connect()
        assert self._pool is not None
        page_uuid = uuid.UUID(page_id)
        async with self._pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT p.id, p.workspace_id, w.organization_id, p.title,
                       p.content_text, p.version, p.is_archived
                FROM pages p
                JOIN workspaces w ON w.id = p.workspace_id
                WHERE p.id = $1
                """,
                page_uuid,
            )
            if row is None:
                return None
            share_rows = await conn.fetch(
                "SELECT user_id FROM page_shares WHERE page_id = $1", page_uuid
            )
            tags = [f"ws:{row['workspace_id']}"]
            for s in sorted({str(r["user_id"]) for r in share_rows}):
                tags.append(f"user:{s}")
            return {
                "page_id": str(row["id"]),
                "workspace_id": str(row["workspace_id"]),
                "organization_id": str(row["organization_id"]),
                "title": row["title"],
                "content_text": row["content_text"],
                "version": int(row["version"]),
                "is_archived": bool(row["is_archived"]),
                "acl_tags": tags,
            }

    async def _sync_opensearch_upsert(self, page_id: str, chunks: list[ChunkRecord]) -> None:
        assert self.opensearch_url is not None
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                await client.post(
                    f"{self.opensearch_url}/{self.opensearch_index}/_delete_by_query",
                    json={"query": {"term": {"page_id": page_id}}},
                )
                for c in chunks:
                    await client.put(
                        f"{self.opensearch_url}/{self.opensearch_index}/_doc/{c.id}",
                        json={
                            "id": c.id,
                            "organization_id": c.organization_id,
                            "workspace_id": c.workspace_id,
                            "page_id": c.page_id,
                            "chunk_index": c.chunk_index,
                            "heading": c.heading,
                            "page_title": c.page_title,
                            "chunk_text": c.chunk_text,
                            "acl_tags": c.acl_tags,
                            "page_version": c.page_version,
                        },
                    )
        except Exception as exc:
            logger.warning("OpenSearch sync skipped/failed: %s", exc)


class InMemoryChunkStore:
    """In-memory ChunkStore used for deterministic unit tests."""

    def __init__(self) -> None:
        self.chunks: dict[str, list[ChunkRecord]] = {}
        self.pages: dict[str, dict[str, object]] = {}

    async def upsert_page_chunks(self, page_id: str, chunks: list[ChunkRecord]) -> None:
        self.chunks[page_id] = list(chunks)

    async def delete_page_chunks(self, page_id: str) -> None:
        self.chunks.pop(page_id, None)

    async def update_page_acl_tags(self, page_id: str, acl_tags: list[str]) -> None:
        existing = self.chunks.get(page_id, [])
        self.chunks[page_id] = [
            ChunkRecord(
                id=c.id,
                organization_id=c.organization_id,
                workspace_id=c.workspace_id,
                page_id=c.page_id,
                chunk_index=c.chunk_index,
                heading=c.heading,
                page_title=c.page_title,
                chunk_text=c.chunk_text,
                acl_tags=list(acl_tags),
                embedding=c.embedding,
                page_version=c.page_version,
            )
            for c in existing
        ]

    async def load_page_for_reindex(self, page_id: str) -> dict[str, object] | None:
        return self.pages.get(page_id)
