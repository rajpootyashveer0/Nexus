"""Tests for Phase 4 AI budgets, usage aggregation endpoints, and approval-gated proposals."""

from __future__ import annotations

from collections.abc import Callable

from httpx import AsyncClient


async def test_agent_edits_apply_only_after_approval_and_enforce_rbac(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Pending agent edit proposals never alter the page until explicitly approved."""
    owner_h = auth_headers("sub-p4-owner", "p4owner@acme.test", "P4 Owner")
    viewer_h = auth_headers("sub-p4-viewer", "p4viewer@acme.test", "P4 Viewer")

    await client.get("/api/v1/me", headers=owner_h)
    await client.get("/api/v1/me", headers=viewer_h)

    org_id = (
        await client.post(
            "/api/v1/orgs", json={"name": "AgentOrg", "slug": "agent-org"}, headers=owner_h
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"email": "p4viewer@acme.test", "role": "member"},
        headers=owner_h,
    )
    ws_id = (
        await client.post(
            f"/api/v1/orgs/{org_id}/workspaces",
            json={"name": "AgentWS", "slug": "agent-ws"},
            headers=owner_h,
        )
    ).json()["id"]
    await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "p4viewer@acme.test", "role": "viewer"},
        headers=owner_h,
    )
    page_id = (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/pages",
            json={"title": "Original Title", "content_text": "Original body"},
            headers=owner_h,
        )
    ).json()["id"]

    # Create pending proposal
    prop_res = await client.post(
        f"/api/v1/pages/{page_id}/proposals",
        json={
            "instruction": "Add incident checklist",
            "proposed_title": "Original Title",
            "proposed_content_text": "Original body\n\n## Checklist\n- Verify pods",
            "proposed_content_json": {
                "type": "doc",
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": "Original body"}],
                    }
                ],
            },
            "rationale": "Added operational checklist.",
        },
        headers=owner_h,
    )
    assert prop_res.status_code == 201
    prop_id = prop_res.json()["id"]
    assert prop_res.json()["status"] == "pending"

    # Page MUST remain unchanged while proposal is pending
    page_before = (await client.get(f"/api/v1/pages/{page_id}", headers=owner_h)).json()
    assert page_before["content_text"] == "Original body"
    assert page_before["version"] == 1

    # Viewer cannot propose, approve, or reject
    assert (
        await client.post(
            f"/api/v1/pages/{page_id}/proposals/{prop_id}/approve", headers=viewer_h
        )
    ).status_code == 403

    # Approve proposal -> applies edit and creates new version
    app_res = await client.post(
        f"/api/v1/pages/{page_id}/proposals/{prop_id}/approve", headers=owner_h
    )
    assert app_res.status_code == 200
    assert app_res.json()["status"] == "applied"

    page_after = (await client.get(f"/api/v1/pages/{page_id}", headers=owner_h)).json()
    assert "Checklist" in page_after["content_text"]
    assert page_after["version"] == 2

    # Second proposal rejected -> page remains at v2
    prop2 = (
        await client.post(
            f"/api/v1/pages/{page_id}/proposals",
            json={
                "instruction": "Bad rewrite",
                "proposed_title": "Bad",
                "proposed_content_text": "Bad",
                "proposed_content_json": {"type": "doc", "content": []},
            },
            headers=owner_h,
        )
    ).json()
    rej_res = await client.post(
        f"/api/v1/pages/{page_id}/proposals/{prop2['id']}/reject", headers=owner_h
    )
    assert rej_res.status_code == 200
    assert rej_res.json()["status"] == "rejected"
    assert (await client.get(f"/api/v1/pages/{page_id}", headers=owner_h)).json()["version"] == 2


async def test_org_ai_budget_and_usage_summary(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Organization quotas track monthly_ai_budget_usd and aggregate usage stats."""
    owner_h = auth_headers("sub-p4-budget", "budget@acme.test", "Budget Owner")
    await client.get("/api/v1/me", headers=owner_h)

    org_id = (
        await client.post(
            "/api/v1/orgs", json={"name": "BudgetOrg", "slug": "budget-org"}, headers=owner_h
        )
    ).json()["id"]

    q_res = await client.patch(
        f"/api/v1/orgs/{org_id}/quota",
        json={"monthly_ai_budget_usd": 5.0},
        headers=owner_h,
    )
    assert q_res.status_code == 200
    assert q_res.json()["monthly_ai_budget_usd"] == 5.0

    await client.post(
        f"/api/v1/orgs/{org_id}/ai-usage",
        json={
            "model": "gpt-4o-mini",
            "prompt_tokens": 500,
            "completion_tokens": 200,
            "cost_usd": 1.25,
            "latency_ms": 180.0,
            "cached": False,
        },
        headers=owner_h,
    )
    summary = (
        await client.post(
            f"/api/v1/orgs/{org_id}/ai-usage",
            json={
                "model": "gpt-4o-mini",
                "prompt_tokens": 500,
                "completion_tokens": 200,
                "cost_usd": 0.0,
                "latency_ms": 4.0,
                "cached": True,
            },
            headers=owner_h,
        )
    ).json()
    assert summary["monthly_budget_usd"] == 5.0
    assert summary["current_month_spend_usd"] == 1.25
    assert summary["remaining_budget_usd"] == 3.75
    assert summary["total_requests"] == 2
    assert summary["cache_hits"] == 1
    assert summary["cache_hit_rate"] == 0.5
