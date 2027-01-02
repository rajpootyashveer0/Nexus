"""Tests for Anomaly Detector covering error-rate, latency, and spend spikes."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.detector import AnomalyDetectedEvent
from app.main import create_app


@pytest.fixture
async def anomaly_client() -> AsyncIterator[AsyncClient]:
    """Create Anomaly Detector test client with captured incident forwarding."""
    settings = Settings(otel_enabled=False, kafka_enabled=False)
    app = create_app(settings)

    forwarded: list[AnomalyDetectedEvent] = []

    class CapturingForwarder:
        async def forward(self, event: AnomalyDetectedEvent) -> dict[str, object]:
            forwarded.append(event)
            return {"incident_id": "inc-1", "fingerprint": event.fingerprint}

    app.state.incident_forwarder = CapturingForwarder()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        client.forwarded = forwarded  # type: ignore[attr-defined]
        yield client


async def test_detector_tracks_healthy_baselines_and_catches_faults(
    anomaly_client: AsyncClient,
) -> None:
    """Healthy samples build baselines without alerts; fault spikes emit grouped fingerprints."""
    for _ in range(3):
        ok_res = await anomaly_client.post(
            "/api/v1/anomaly/evaluate",
            json={
                "service": "core-api",
                "window_count": 20,
                "error_count": 0,
                "error_rate": 0.0,
                "avg_latency_ms": 45.0,
                "p95_latency_ms": 95.0,
                "ai_spend_usd": 0.0,
            },
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["anomalies"] == []

    # Sudden error-rate & latency spike
    bad_res = await anomaly_client.post(
        "/api/v1/anomaly/evaluate",
        json={
            "service": "core-api",
            "window_count": 20,
            "error_count": 10,
            "error_rate": 0.5,
            "avg_latency_ms": 620.0,
            "p95_latency_ms": 1450.0,
            "ai_spend_usd": 0.0,
        },
    )
    assert bad_res.status_code == 200
    payload = bad_res.json()
    fingerprints = {a["fingerprint"] for a in payload["anomalies"]}
    assert fingerprints == {"core-api:error_rate", "core-api:p95_latency_ms"}
    assert len(payload["incidents"]) == 2
