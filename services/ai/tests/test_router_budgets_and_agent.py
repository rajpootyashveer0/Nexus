"""Tests for centralized LLMRouter, caching, per-tenant budget stops, and agent proposals."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.auth import AclResolver, CallerContext, get_acl_resolver
from app.config import Settings, get_settings
from app.main import (
    ProposalClient,
    create_app,
    get_budget_controller,
    get_cache,
    get_proposal_client,
    get_retriever,
    get_usage_publisher,
)
from app.retrieval import IndexedChunk, InMemoryHybridRetriever, embed_local
from app.router import InMemoryBudgetController, InMemoryResponseCache, UsagePublisher


@pytest.fixture
async def router_fixture() -> AsyncIterator[
    tuple[AsyncClient, InMemoryBudgetController, list[dict[str, Any]], dict[str, dict[str, Any]]]
]:
    """Assemble AI app with in-memory cache, budget controller, usage hook, and fake Core API."""
    settings = Settings(otel_enabled=False, kafka_enabled=False, redis_url="")
    app = create_app(settings)

    cache = InMemoryResponseCache()
    budgets = InMemoryBudgetController(budgets={"org-tight": 0.0005})
    usage_events: list[dict[str, Any]] = []
    publisher = UsagePublisher(settings)

    async def capture_usage(ev: dict[str, Any]) -> None:
        usage_events.append(ev)

    publisher.set_hook(capture_usage)

    pages: dict[str, dict[str, Any]] = {
        "page-1": {
            "id": "page-1",
            "title": "Service Runbook",
            "content_text": "Restart worker pods.",
            "effective_role": "editor",
        },
        "page-ro": {
            "id": "page-ro",
            "title": "Readonly Page",
            "content_text": "Locked text.",
            "effective_role": "viewer",
        },
    }
    created_proposals: dict[str, dict[str, Any]] = {}

    class StubProposalClient:
        async def get_page(self, page_id: str, auth_headers: dict[str, str]) -> dict[str, Any]:
            _ = auth_headers
            return pages[page_id]

        async def create_proposal(
            self, page_id: str, payload: dict[str, Any], auth_headers: dict[str, str]
        ) -> dict[str, Any]:
            _ = auth_headers
            prop = {
                "id": f"prop-{len(created_proposals) + 1}",
                "page_id": page_id,
                "status": "pending",
                **payload,
            }
            created_proposals[prop["id"]] = prop
            return prop

    class StubAclResolver:
        async def resolve(
            self, *, authorization: str | None, gateway_headers: dict[str, str]
        ) -> CallerContext:
            _ = gateway_headers
            if authorization == "Bearer tight-token":
                return CallerContext(
                    "u-1", "sub-1", "u1@acme.test", ["ws:ws-1", "user:u-1"], ["org-tight"]
                )
            return CallerContext(
                "u-2", "sub-2", "u2@acme.test", ["ws:ws-1", "user:u-2"], ["org-rich"]
            )

    retriever = InMemoryHybridRetriever(
        [
            IndexedChunk(
                id="c1",
                page_id="page-1",
                workspace_id="ws-1",
                page_title="Service Runbook",
                heading="Ops",
                chunk_index=0,
                chunk_text="Use kubectl rollout undo deployment/nexus to recover.",
                acl_tags=["ws:ws-1"],
                embedding=embed_local("Service Runbook Ops Use kubectl rollout undo"),
            )
        ]
    )

    resolver: AclResolver = StubAclResolver()
    prop_client: ProposalClient = StubProposalClient()
    app.dependency_overrides[get_acl_resolver] = lambda: resolver
    app.dependency_overrides[get_retriever] = lambda: retriever
    app.dependency_overrides[get_cache] = lambda: cache
    app.dependency_overrides[get_budget_controller] = lambda: budgets
    app.dependency_overrides[get_usage_publisher] = lambda: publisher
    app.dependency_overrides[get_proposal_client] = lambda: prop_client
    app.dependency_overrides[get_settings] = lambda: settings

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, budgets, usage_events, created_proposals


async def test_llm_router_caches_responses_and_stops_overspend(
    router_fixture: tuple[
        AsyncClient, InMemoryBudgetController, list[dict[str, Any]], dict[str, dict[str, Any]]
    ],
) -> None:
    """Identical queries hit cache at $0 cost; uncached overspend returns 402."""
    client, _budgets, usage_events, _proposals = router_fixture

    # First call -> uncached
    r1 = await client.post(
        "/api/v1/ai/chat",
        json={"question": "How do I recover with kubectl?"},
        headers={"Authorization": "Bearer tight-token"},
    )
    assert r1.status_code == 200
    assert r1.json()["cached"] is False
    assert r1.json()["prompt_version"] == "rag_chat@v1"

    # Second identical call -> cache hit at $0 cost (allowed even with tight budget!)
    r2 = await client.post(
        "/api/v1/ai/chat",
        json={"question": "How do I recover with kubectl?"},
        headers={"Authorization": "Bearer tight-token"},
    )
    assert r2.status_code == 200
    assert r2.json()["cached"] is True
    assert r2.json()["estimated_cost_usd"] == 0.0

    # New large uncached summarize call pushes org-tight over $0.0005 -> blocked with 402
    r3 = await client.post(
        "/api/v1/ai/summarize",
        json={"text": "Large document text. " * 250},
        headers={"Authorization": "Bearer tight-token"},
    )
    assert r3.status_code == 402
    assert "budget exceeded" in r3.json()["detail"].lower()

    assert len(usage_events) == 2
    assert usage_events[0]["event_type"] == "usage.logged"
    assert usage_events[1]["cached"] is True


async def test_agent_propose_creates_pending_proposal_and_blocks_viewer(
    router_fixture: tuple[
        AsyncClient, InMemoryBudgetController, list[dict[str, Any]], dict[str, dict[str, Any]]
    ],
) -> None:
    """Agent creates pending proposal with prompt version and never allows viewer edits."""
    client, _budgets, _events, created_proposals = router_fixture

    res = await client.post(
        "/api/v1/ai/agent/propose",
        json={"page_id": "page-1", "instruction": "Add rollback steps"},
        headers={"Authorization": "Bearer rich-token"},
    )
    assert res.status_code == 200
    prop = res.json()["proposal"]
    assert prop["status"] == "pending"
    assert prop["prompt_version"] == "agent_edit@v1"
    assert "Agent Proposal" in prop["proposed_content_text"]
    assert prop["id"] in created_proposals

    # Viewer cannot ask agent to propose edits
    ro_res = await client.post(
        "/api/v1/ai/agent/propose",
        json={"page_id": "page-ro", "instruction": "Edit readonly page"},
        headers={"Authorization": "Bearer rich-token"},
    )
    assert ro_res.status_code == 403
