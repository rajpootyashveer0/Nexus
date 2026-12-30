"""Unit tests for Usage & Cost Aggregator."""

from __future__ import annotations

from datetime import date

from app.aggregator import InMemoryUsageStore, UsageProcessor


async def test_usage_processor_aggregates_spend_tokens_cache_and_latency() -> None:
    """Processor aggregates uncached and cached usage.logged events accurately."""
    store = InMemoryUsageStore()
    processor = UsageProcessor(store=store)

    org_id = "11111111-1111-1111-1111-111111111111"
    await processor.handle_event(
        {
            "event_type": "usage.logged",
            "occurred_at": "2026-12-30T10:00:00Z",
            "organization_id": org_id,
            "user_id": "22222222-2222-2222-2222-222222222222",
            "operation": "rag_chat",
            "model": "gpt-4o-mini",
            "prompt_tokens": 400,
            "completion_tokens": 120,
            "estimated_cost_usd": 0.0025,
            "latency_ms": 140.0,
            "cached": False,
        }
    )
    await processor.handle_event(
        {
            "event_type": "usage.logged",
            "occurred_at": "2026-12-30T10:01:00Z",
            "organization_id": org_id,
            "user_id": "22222222-2222-2222-2222-222222222222",
            "operation": "rag_chat",
            "model": "gpt-4o-mini",
            "prompt_tokens": 400,
            "completion_tokens": 120,
            "estimated_cost_usd": 0.0,
            "latency_ms": 3.0,
            "cached": True,
        }
    )

    assert processor.processed_count == 2
    row = store.rows[(org_id, date(2026, 12, 30), "gpt-4o-mini")]
    assert row.request_count == 2
    assert row.cache_hits == 1
    assert row.prompt_tokens == 800
    assert row.completion_tokens == 240
    assert round(row.total_cost_usd, 6) == 0.0025
    assert row.total_latency_ms == 143.0
