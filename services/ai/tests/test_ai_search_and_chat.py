"""Integration tests for AI hybrid search, citations, summarize, rewrite, and eval gate."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth import AclResolver, CallerContext, get_acl_resolver
from app.config import Settings, get_settings
from app.main import create_app, get_retriever
from app.retrieval import IndexedChunk, InMemoryHybridRetriever, embed_local
from evals.run_evals import run_eval_suite


@pytest.fixture
def ai_retriever() -> InMemoryHybridRetriever:
    """Seed an in-memory retriever with multi-tenant documents."""
    docs = [
        (
            "c1",
            "page-eng-1",
            "ws-eng",
            "Deployment Runbook",
            "Rollback",
            "Use helm rollback nexus --revision 4 when error budget burn exceeds 5%.",
            ["ws:ws-eng"],
        ),
        (
            "c2",
            "page-sec-1",
            "ws-sec",
            "Security Key Rotation",
            "Secrets",
            "Master vault unseal key is stored in offline HSM custody.",
            ["ws:ws-sec"],
        ),
    ]
    retriever = InMemoryHybridRetriever()
    for cid, pid, wid, title, heading, text, tags in docs:
        retriever.add_chunk(
            IndexedChunk(
                id=cid,
                page_id=pid,
                workspace_id=wid,
                page_title=title,
                heading=heading,
                chunk_index=0,
                chunk_text=text,
                acl_tags=tags,
                embedding=embed_local(f"{title}\n{heading}\n{text}"),
            )
        )
    return retriever


@pytest.fixture
async def ai_client(ai_retriever: InMemoryHybridRetriever) -> AsyncIterator[AsyncClient]:
    """Create HTTPX client wired to test AI app with token-mapped ACL resolver."""
    settings = Settings(otel_enabled=False, kafka_enabled=False, redis_url="")
    app = create_app(settings)

    class StubAclResolver:
        async def resolve(
            self, *, authorization: str | None, gateway_headers: dict[str, str]
        ) -> CallerContext:
            if authorization == "Bearer eng-token":
                return CallerContext(
                    "u-eng", "sub-eng", "eng@acme.test", ["ws:ws-eng", "user:u-eng"]
                )
            if authorization == "Bearer sec-token":
                return CallerContext(
                    "u-sec", "sub-sec", "sec@acme.test", ["ws:ws-sec", "user:u-sec"]
                )
            raise AssertionError("Unexpected auth")

    resolver: AclResolver = StubAclResolver()
    app.dependency_overrides[get_acl_resolver] = lambda: resolver
    app.dependency_overrides[get_retriever] = lambda: ai_retriever
    app.dependency_overrides[get_settings] = lambda: settings

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client


async def test_hybrid_search_chat_citations_and_transforms(ai_client: AsyncClient) -> None:
    """Search, RAG chat with citations, summarize, and rewrite work for authorized users."""
    search_res = await ai_client.post(
        "/api/v1/ai/search",
        json={"query": "helm rollback error budget", "top_k": 3},
        headers={"Authorization": "Bearer eng-token"},
    )
    assert search_res.status_code == 200
    hits = search_res.json()["results"]
    assert len(hits) == 1
    assert hits[0]["page_id"] == "page-eng-1"

    chat_res = await ai_client.post(
        "/api/v1/ai/chat",
        json={"question": "How do I rollback when error budget burn is high?"},
        headers={"Authorization": "Bearer eng-token"},
    )
    assert chat_res.status_code == 200
    chat = chat_res.json()
    assert "[1]" in chat["answer"]
    assert chat["citations"][0]["page_id"] == "page-eng-1"

    sum_res = await ai_client.post(
        "/api/v1/ai/summarize",
        json={"text": "First sentence about Nexus. Second sentence about Kafka."},
        headers={"Authorization": "Bearer eng-token"},
    )
    assert sum_res.status_code == 200
    assert "Summary:" in sum_res.json()["result"]

    rew_res = await ai_client.post(
        "/api/v1/ai/rewrite",
        json={"text": "Draft notes.", "instruction": "Executive tone"},
        headers={"Authorization": "Bearer eng-token"},
    )
    assert rew_res.status_code == 200
    assert "Executive tone" in rew_res.json()["result"]


async def test_golden_eval_suite_passes_ci_thresholds() -> None:
    """CI quality gate passes recall@k and zero-leak checks on the golden set."""
    summary = await run_eval_suite()
    assert summary.permission_leaks == 0
    assert summary.recall_at_k >= 0.85
    assert summary.answer_grounding_rate >= 0.85
