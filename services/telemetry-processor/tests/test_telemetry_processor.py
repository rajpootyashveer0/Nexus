"""Unit and API tests for Telemetry Processor service."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.main import create_app
from app.processor import ServiceSliSnapshot


@pytest.fixture
async def telemetry_client() -> AsyncIterator[AsyncClient]:
    """Create Telemetry Processor client with stubbed Anomaly forwarder."""
    settings = Settings(otel_enabled=False, kafka_enabled=False)
    app = create_app(settings)

    class StubForwarder:
        def __init__(self) -> None:
            self.seen: list[ServiceSliSnapshot] = []

        async def evaluate(self, snapshot: ServiceSliSnapshot) -> list[dict[str, object]]:
            self.seen.append(snapshot)
            if snapshot.error_rate > 0.05 or snapshot.p95_latency_ms > 800:
                return [{"fingerprint": f"{snapshot.service}:error_rate"}]
            return []

    forwarder = StubForwarder()
    app.state.anomaly_forwarder = forwarder
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_ingest_computes_slis_metrics_and_fault_injection(
    telemetry_client: AsyncClient,
) -> None:
    """Ingesting samples updates SLIs, Prometheus /metrics, and triggers fault forwarding."""
    ingest_res = await telemetry_client.post(
        "/api/v1/telemetry/ingest",
        json={
            "events": [
                {"service": "core-api", "route": "/pages", "status_code": 200, "latency_ms": 40},
                {"service": "core-api", "route": "/pages", "status_code": 200, "latency_ms": 80},
            ]
        },
    )
    assert ingest_res.status_code == 200
    data = ingest_res.json()
    assert data["ingested"] == 2
    assert data["snapshots"][0]["error_rate"] == 0.0
    assert data["snapshots"][0]["error_budget_remaining"] == 1.0
    assert data["anomalies_triggered"] == []

    fault_res = await telemetry_client.post(
        "/api/v1/telemetry/inject-fault",
        json={"service": "core-api", "fault_type": "error_burst", "count": 10},
    )
    assert fault_res.status_code == 200
    fault_data = fault_res.json()
    assert fault_data["snapshots"][0]["error_rate"] > 0.5
    assert fault_data["snapshots"][0]["burn_rate"] > 10.0
    assert len(fault_data["anomalies_triggered"]) == 1

    metrics_res = await telemetry_client.get("/metrics")
    assert metrics_res.status_code == 200
    assert 'nexus_service_error_rate{service="core-api"}' in metrics_res.text
    assert 'nexus_service_error_budget_burn_rate{service="core-api"}' in metrics_res.text
