"""Tests for Incident Engine alert grouping and Runbook RAG diagnosis."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app


@pytest.fixture
async def incident_client() -> AsyncIterator[AsyncClient]:
    """Create Incident Engine test client with captured remediation proposals."""
    settings = Settings(otel_enabled=False, kafka_enabled=False, database_url="")
    app = create_app(settings)

    proposals: list[dict[str, Any]] = []

    class StubRemediator:
        async def propose(
            self,
            *,
            incident_id: str,
            action: str,
            target_service: str,
            parameters: dict[str, Any],
            reason: str,
        ) -> dict[str, Any]:
            pid = f"prop-{len(proposals) + 1}"
            proposals.append(
                {
                    "id": pid,
                    "incident_id": incident_id,
                    "action": action,
                    "target_service": target_service,
                    "parameters": parameters,
                    "reason": reason,
                }
            )
            return {"id": pid, "status": "pending"}

    app.state.remediator_client = StubRemediator()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.proposals = proposals  # type: ignore[attr-defined]
        yield client


async def test_incident_groups_repeated_anomalies_and_suggests_cause_via_runbook_rag(
    incident_client: AsyncClient,
) -> None:
    """Two anomalies with same fingerprint group into 1 incident with runbook root-cause RAG."""
    first = await incident_client.post(
        "/api/v1/incidents/ingest-anomaly",
        json={
            "fingerprint": "ai:p95_latency_ms",
            "service": "ai",
            "metric_name": "p95_latency_ms",
            "observed_value": 1450.0,
            "baseline_value": 110.0,
            "z_score": 5.2,
            "severity": "high",
            "symptom_summary": "p95 latency 1450.0ms exceeded SLO 800ms on ai",
        },
    )
    assert first.status_code == 200
    body1 = first.json()
    assert body1["created"] is True
    assert body1["grouped"] is False
    inc1 = body1["incident"]
    assert inc1["anomaly_count"] == 1
    assert inc1["suggested_action"] == "scale"
    assert len(inc1["runbook_citations"]) >= 1
    assert "high-latency.md" in inc1["runbook_citations"][0]["source"]
    assert inc1["proposal_id"] == "prop-1"

    # Second anomaly with same fingerprint must group rather than duplicate incident or proposal
    second = await incident_client.post(
        "/api/v1/incidents/ingest-anomaly",
        json={
            "fingerprint": "ai:p95_latency_ms",
            "service": "ai",
            "metric_name": "p95_latency_ms",
            "observed_value": 1620.0,
            "baseline_value": 110.0,
            "z_score": 6.1,
            "severity": "critical",
            "symptom_summary": "p95 latency 1620.0ms exceeded SLO 800ms on ai",
        },
    )
    assert second.status_code == 200
    body2 = second.json()
    assert body2["created"] is False
    assert body2["grouped"] is True
    assert body2["incident"]["id"] == inc1["id"]
    assert body2["incident"]["anomaly_count"] == 2
    assert body2["incident"]["severity"] == "critical"
    assert len(incident_client.proposals) == 1  # type: ignore[attr-defined]
