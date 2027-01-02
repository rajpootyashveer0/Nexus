"""Rolling-window telemetry SLI aggregation, Prometheus formatting, and anomaly forwarding."""

from __future__ import annotations

import logging
import math
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class TelemetryEvent(BaseModel):
    """Telemetry metric sample emitted by Nexus services."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str = "telemetry.metric.v1"
    service: str = Field(min_length=1, max_length=80)
    route: str = Field(default="/", min_length=1, max_length=255)
    status_code: int = Field(default=200, ge=100, le=599)
    latency_ms: float = Field(ge=0.0)
    error: bool = False
    cost_usd: float = Field(default=0.0, ge=0.0)
    trace_id: str | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))


class ServiceSliSnapshot(BaseModel):
    """Rolling SLI and SLO error-budget snapshot for one service."""

    service: str
    window_count: int
    error_count: int
    error_rate: float
    avg_latency_ms: float
    p95_latency_ms: float
    ai_spend_usd: float
    error_budget_remaining: float
    burn_rate: float
    updated_at: datetime


class AnomalyForwarder(Protocol):
    """Protocol for forwarding SLI snapshots to the Anomaly Detector."""

    async def evaluate(self, snapshot: ServiceSliSnapshot) -> list[dict[str, Any]]:
        """Evaluate an SLI snapshot for anomalies."""


class HttpAnomalyForwarder:
    """HTTP client forwarding SLI snapshots to services/anomaly."""

    def __init__(self, anomaly_service_url: str) -> None:
        self.base_url = anomaly_service_url.rstrip("/")

    async def evaluate(self, snapshot: ServiceSliSnapshot) -> list[dict[str, Any]]:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.post(
                    f"{self.base_url}/api/v1/anomaly/evaluate",
                    json=snapshot.model_dump(mode="json"),
                )
            if res.status_code >= 400:
                logger.warning("Anomaly detector rejected snapshot: %s", res.text)
                return []
            data = res.json()
            return list(data.get("anomalies", []))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to reach anomaly detector: %s", exc)
            return []


class TelemetryStore:
    """Rolling window telemetry store computing per-service SLIs and Prometheus metrics."""

    def __init__(self, *, window_size: int = 200, error_rate_slo: float = 0.05) -> None:
        self.window_size = window_size
        self.error_rate_slo = max(error_rate_slo, 0.0001)
        self._windows: dict[str, deque[TelemetryEvent]] = defaultdict(
            lambda: deque(maxlen=self.window_size)
        )
        self._total_requests: dict[str, int] = defaultdict(int)

    def ingest(self, events: list[TelemetryEvent]) -> list[ServiceSliSnapshot]:
        """Ingest telemetry samples and return updated snapshots for touched services."""
        touched: set[str] = set()
        for ev in events:
            self._windows[ev.service].append(ev)
            self._total_requests[ev.service] += 1
            touched.add(ev.service)
        return [self.snapshot_for(svc) for svc in sorted(touched)]

    def snapshot_for(self, service: str) -> ServiceSliSnapshot:
        """Compute rolling SLI snapshot for a service."""
        samples = list(self._windows.get(service, ()))
        if not samples:
            return ServiceSliSnapshot(
                service=service,
                window_count=0,
                error_count=0,
                error_rate=0.0,
                avg_latency_ms=0.0,
                p95_latency_ms=0.0,
                ai_spend_usd=0.0,
                error_budget_remaining=1.0,
                burn_rate=0.0,
                updated_at=datetime.now(UTC),
            )

        n = len(samples)
        error_count = sum(1 for s in samples if s.error or s.status_code >= 500)
        error_rate = error_count / n
        latencies = sorted(s.latency_ms for s in samples)
        avg_latency = sum(latencies) / n
        p95_idx = min(n - 1, max(0, math.ceil(0.95 * n) - 1))
        p95_latency = latencies[p95_idx]
        ai_spend = sum(s.cost_usd for s in samples)
        burn_rate = error_rate / self.error_rate_slo
        budget_remaining = max(0.0, round(1.0 - burn_rate, 4))

        return ServiceSliSnapshot(
            service=service,
            window_count=n,
            error_count=error_count,
            error_rate=round(error_rate, 6),
            avg_latency_ms=round(avg_latency, 3),
            p95_latency_ms=round(p95_latency, 3),
            ai_spend_usd=round(ai_spend, 6),
            error_budget_remaining=budget_remaining,
            burn_rate=round(burn_rate, 3),
            updated_at=datetime.now(UTC),
        )

    def list_snapshots(self) -> list[ServiceSliSnapshot]:
        """List SLI snapshots for all observed services."""
        return [self.snapshot_for(svc) for svc in sorted(self._windows.keys())]

    def render_prometheus_metrics(self) -> str:
        """Render Prometheus exposition text format for all observed services."""
        lines = [
            "# HELP nexus_service_requests_total Total telemetry events observed.",
            "# TYPE nexus_service_requests_total counter",
            "# HELP nexus_service_error_rate Rolling HTTP error rate.",
            "# TYPE nexus_service_error_rate gauge",
            "# HELP nexus_service_p95_latency_ms Rolling p95 request latency in ms.",
            "# TYPE nexus_service_p95_latency_ms gauge",
            "# HELP nexus_service_ai_spend_usd Rolling window AI spend in USD.",
            "# TYPE nexus_service_ai_spend_usd gauge",
            "# HELP nexus_service_error_budget_burn_rate Error budget burn rate vs SLO.",
            "# TYPE nexus_service_error_budget_burn_rate gauge",
        ]
        for snap in self.list_snapshots():
            svc = snap.service.replace('"', '\\"')
            total = self._total_requests.get(snap.service, snap.window_count)
            lines.append(f'nexus_service_requests_total{{service="{svc}"}} {total}')
            lines.append(f'nexus_service_error_rate{{service="{svc}"}} {snap.error_rate}')
            lines.append(f'nexus_service_p95_latency_ms{{service="{svc}"}} {snap.p95_latency_ms}')
            lines.append(f'nexus_service_ai_spend_usd{{service="{svc}"}} {snap.ai_spend_usd}')
            lines.append(
                f'nexus_service_error_budget_burn_rate{{service="{svc}"}} {snap.burn_rate}'
            )
        return "\n".join(lines) + "\n"
