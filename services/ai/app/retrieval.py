"""Hybrid search (vector + keyword + RRF + reranking) with strict IN-QUERY ACL filtering."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Protocol

import asyncpg
import httpx

TOKEN_RE = re.compile(r"[a-z0-9]+")


def embed_local(text: str, dim: int = 384) -> list[float]:
    """Deterministic 384-dim feature-hashed embedding matching services/indexer."""
    vec = [0.0] * dim
    words = TOKEN_RE.findall(text.lower())

    features: list[tuple[str, float]] = []
    for w in words:
        features.append((f"w:{w}", 2.0))
        if len(w) >= 3:
            for i in range(len(w) - 2):
                features.append((f"c3:{w[i:i+3]}", 0.6))
    for i in range(len(words) - 1):
        features.append((f"bg:{words[i]}_{words[i+1]}", 1.5))
    if not features:
        features.append(("empty", 1.0))

    for feat, weight in features:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        bucket = int.from_bytes(digest[:4], "little") % dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[bucket] += sign * weight

    norm = math.sqrt(sum(v * v for v in vec))
    return [v / norm for v in vec] if norm > 0.0 else vec


async def embed_query(
    text: str,
    *,
    provider: str,
    model: str,
    dim: int,
    api_base: str,
    api_key: str | None,
) -> list[float]:
    """Compute query embedding using configured provider or deterministic local."""
    if provider == "openai" and api_key:
        async with httpx.AsyncClient(timeout=20.0) as client:
            res = await client.post(
                f"{api_base.rstrip('/')}/embeddings",
                headers={"Authorization": f"Bearer {api_key}"},
                json={"input": [text], "model": model, "dimensions": dim},
            )
            res.raise_for_status()
            return list(res.json()["data"][0]["embedding"])
    return embed_local(text, dim=dim)


def format_pgvector(vec: list[float]) -> str:
    """Format vector literal for pgvector SQL."""
    return "[" + ",".join(f"{v:.6f}" for v in vec) + "]"


@dataclass(frozen=True)
class IndexedChunk:
    """Chunk representation stored in memory or loaded from DB."""

    id: str
    page_id: str
    workspace_id: str
    page_title: str
    heading: str
    chunk_index: int
    chunk_text: str
    acl_tags: list[str]
    embedding: list[float]


@dataclass(frozen=True)
class RetrievedChunk:
    """Ranked search hit returned by hybrid retrieval + reranker."""

    chunk_id: str
    page_id: str
    workspace_id: str
    page_title: str
    heading: str
    chunk_index: int
    chunk_text: str
    acl_tags: list[str]
    score: float
    vector_score: float
    keyword_score: float


def rerank_candidates(
    query: str, candidates: list[RetrievedChunk], top_k: int
) -> list[RetrievedChunk]:
    """Lightweight deterministic reranker combining RRF score with lexical phrase overlap."""
    q_tokens = set(TOKEN_RE.findall(query.lower()))
    q_lower = query.lower().strip()
    rescored: list[RetrievedChunk] = []

    for c in candidates:
        haystack = f"{c.page_title} {c.heading} {c.chunk_text}".lower()
        c_tokens = set(TOKEN_RE.findall(haystack))
        overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens))
        phrase_bonus = 0.25 if q_lower and q_lower in haystack else 0.0
        final_score = round(c.score * 0.65 + overlap * 0.35 + phrase_bonus, 6)
        rescored.append(
            RetrievedChunk(
                chunk_id=c.chunk_id,
                page_id=c.page_id,
                workspace_id=c.workspace_id,
                page_title=c.page_title,
                heading=c.heading,
                chunk_index=c.chunk_index,
                chunk_text=c.chunk_text,
                acl_tags=c.acl_tags,
                score=final_score,
                vector_score=c.vector_score,
                keyword_score=c.keyword_score,
            )
        )

    rescored.sort(key=lambda item: item.score, reverse=True)
    return rescored[:top_k]


def reciprocal_rank_fusion(
    vector_hits: list[tuple[IndexedChunk, float]],
    keyword_hits: list[tuple[IndexedChunk, float]],
    *,
    rrf_k: int = 60,
) -> list[RetrievedChunk]:
    """Fuse vector and keyword ranked lists via Reciprocal Rank Fusion."""
    by_id: dict[str, IndexedChunk] = {}
    rrf_scores: dict[str, float] = {}
    vec_scores: dict[str, float] = {}
    kw_scores: dict[str, float] = {}

    for rank, (chunk, score) in enumerate(vector_hits, start=1):
        by_id[chunk.id] = chunk
        vec_scores[chunk.id] = score
        rrf_scores[chunk.id] = rrf_scores.get(chunk.id, 0.0) + 1.0 / (rrf_k + rank)

    for rank, (chunk, score) in enumerate(keyword_hits, start=1):
        by_id[chunk.id] = chunk
        kw_scores[chunk.id] = score
        rrf_scores[chunk.id] = rrf_scores.get(chunk.id, 0.0) + 1.0 / (rrf_k + rank)

    fused: list[RetrievedChunk] = []
    for cid, chunk in by_id.items():
        fused.append(
            RetrievedChunk(
                chunk_id=cid,
                page_id=chunk.page_id,
                workspace_id=chunk.workspace_id,
                page_title=chunk.page_title,
                heading=chunk.heading,
                chunk_index=chunk.chunk_index,
                chunk_text=chunk.chunk_text,
                acl_tags=chunk.acl_tags,
                score=rrf_scores[cid],
                vector_score=vec_scores.get(cid, 0.0),
                keyword_score=kw_scores.get(cid, 0.0),
            )
        )
    fused.sort(key=lambda item: item.score, reverse=True)
    return fused


class HybridRetriever(Protocol):
    """Protocol for hybrid retrieval with mandatory in-query ACL filtering."""

    async def search(
        self,
        *,
        query: str,
        query_vector: list[float],
        caller_acl_tags: list[str],
        top_k: int = 5,
        workspace_id: str | None = None,
    ) -> list[RetrievedChunk]:
        """Execute hybrid vector + keyword retrieval filtered INSIDE the query by ACL tags."""


class PostgresHybridRetriever:
    """PostgreSQL pgvector + tsvector (and optional OpenSearch) retriever with in-query ACLs."""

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

    async def search(
        self,
        *,
        query: str,
        query_vector: list[float],
        caller_acl_tags: list[str],
        top_k: int = 5,
        workspace_id: str | None = None,
    ) -> list[RetrievedChunk]:
        """Run pgvector cosine + FTS queries with `acl_tags && $1` inside SQL WHERE."""
        if not caller_acl_tags:
            return []

        await self.connect()
        assert self._pool is not None
        candidate_limit = max(top_k * 4, 20)
        vec_literal = format_pgvector(query_vector)

        async with self._pool.acquire() as conn:
            # 1. Vector similarity query with IN-QUERY ACL filter
            vec_sql = """
                SELECT id, page_id, workspace_id, page_title, heading, chunk_index,
                       chunk_text, acl_tags,
                       1.0 - (embedding <=> $1::vector) AS vec_score
                FROM document_chunks
                WHERE acl_tags && $2::text[]
                  AND ($3::uuid IS NULL OR workspace_id = $3::uuid)
                ORDER BY embedding <=> $1::vector
                LIMIT $4
            """
            vec_rows = await conn.fetch(
                vec_sql, vec_literal, caller_acl_tags, workspace_id, candidate_limit
            )

            # 2. Keyword FTS query with IN-QUERY ACL filter
            kw_sql = """
                SELECT id, page_id, workspace_id, page_title, heading, chunk_index,
                       chunk_text, acl_tags,
                       ts_rank_cd(search_vector, websearch_to_tsquery('english', $1)) AS kw_score
                FROM document_chunks
                WHERE acl_tags && $2::text[]
                  AND ($3::uuid IS NULL OR workspace_id = $3::uuid)
                  AND search_vector @@ websearch_to_tsquery('english', $1)
                ORDER BY kw_score DESC
                LIMIT $4
            """
            kw_rows = await conn.fetch(
                kw_sql, query, caller_acl_tags, workspace_id, candidate_limit
            )

        def to_chunk(r: asyncpg.Record) -> IndexedChunk:
            return IndexedChunk(
                id=str(r["id"]),
                page_id=str(r["page_id"]),
                workspace_id=str(r["workspace_id"]),
                page_title=str(r["page_title"]),
                heading=str(r["heading"]),
                chunk_index=int(r["chunk_index"]),
                chunk_text=str(r["chunk_text"]),
                acl_tags=list(r["acl_tags"]),
                embedding=[],
            )

        vec_hits = [(to_chunk(r), float(r["vec_score"])) for r in vec_rows]
        kw_hits = [(to_chunk(r), float(r["kw_score"])) for r in kw_rows]

        if self.opensearch_url:
            os_hits = await self._search_opensearch(
                query=query,
                caller_acl_tags=caller_acl_tags,
                workspace_id=workspace_id,
                limit=candidate_limit,
            )
            if os_hits:
                kw_hits = os_hits

        fused = reciprocal_rank_fusion(vec_hits, kw_hits)
        return rerank_candidates(query, fused, top_k=top_k)

    async def _search_opensearch(
        self,
        *,
        query: str,
        caller_acl_tags: list[str],
        workspace_id: str | None,
        limit: int,
    ) -> list[tuple[IndexedChunk, float]]:
        """Optional OpenSearch BM25 query with IN-QUERY ACL terms filter."""
        assert self.opensearch_url is not None
        filters: list[dict[str, object]] = [{"terms": {"acl_tags": caller_acl_tags}}]
        if workspace_id:
            filters.append({"term": {"workspace_id": workspace_id}})
        dsl = {
            "size": limit,
            "query": {
                "bool": {
                    "must": [
                        {
                            "multi_match": {
                                "query": query,
                                "fields": ["page_title^2", "heading^1.5", "chunk_text"],
                            }
                        }
                    ],
                    "filter": filters,
                }
            },
        }
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.post(
                    f"{self.opensearch_url}/{self.opensearch_index}/_search",
                    json=dsl,
                )
                res.raise_for_status()
                hits = res.json().get("hits", {}).get("hits", [])
                return [
                    (
                        IndexedChunk(
                            id=str(h["_source"]["id"]),
                            page_id=str(h["_source"]["page_id"]),
                            workspace_id=str(h["_source"]["workspace_id"]),
                            page_title=str(h["_source"]["page_title"]),
                            heading=str(h["_source"]["heading"]),
                            chunk_index=int(h["_source"]["chunk_index"]),
                            chunk_text=str(h["_source"]["chunk_text"]),
                            acl_tags=list(h["_source"]["acl_tags"]),
                            embedding=[],
                        ),
                        float(h.get("_score") or 0.0),
                    )
                    for h in hits
                ]
        except Exception:
            return []


class InMemoryHybridRetriever:
    """In-memory hybrid retriever executing in-query ACL filtering before scoring/ranking."""

    def __init__(self, chunks: list[IndexedChunk] | None = None) -> None:
        self.chunks: list[IndexedChunk] = list(chunks or [])

    def add_chunk(self, chunk: IndexedChunk) -> None:
        """Add or replace a chunk in the in-memory store."""
        self.chunks = [c for c in self.chunks if c.id != chunk.id]
        self.chunks.append(chunk)

    async def search(
        self,
        *,
        query: str,
        query_vector: list[float],
        caller_acl_tags: list[str],
        top_k: int = 5,
        workspace_id: str | None = None,
    ) -> list[RetrievedChunk]:
        """Filter chunks by ACL tags FIRST (inside the query), then score vector + keyword."""
        if not caller_acl_tags:
            return []

        caller_set = set(caller_acl_tags)
        # In-query ACL filter: unauthorized chunks are excluded prior to any scoring
        authorized = [
            c
            for c in self.chunks
            if (caller_set & set(c.acl_tags))
            and (workspace_id is None or c.workspace_id == workspace_id)
        ]
        if not authorized:
            return []

        q_tokens = set(TOKEN_RE.findall(query.lower()))

        vec_scored: list[tuple[IndexedChunk, float]] = []
        kw_scored: list[tuple[IndexedChunk, float]] = []

        for chunk in authorized:
            cos = sum(a * b for a, b in zip(query_vector, chunk.embedding, strict=True))
            vec_scored.append((chunk, float(cos)))

            c_tokens = set(
                TOKEN_RE.findall(f"{chunk.page_title} {chunk.heading} {chunk.chunk_text}".lower())
            )
            kw_overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens))
            if kw_overlap > 0.0:
                kw_scored.append((chunk, float(kw_overlap)))

        vec_scored.sort(key=lambda pair: pair[1], reverse=True)
        kw_scored.sort(key=lambda pair: pair[1], reverse=True)

        fused = reciprocal_rank_fusion(vec_scored[: top_k * 4], kw_scored[: top_k * 4])
        return rerank_candidates(query, fused, top_k=top_k)
