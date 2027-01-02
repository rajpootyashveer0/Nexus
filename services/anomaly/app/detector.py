"""Hybrid Z-score + SLO threshold anomaly detection over service SLI snapshots."""

from __future__ import annotations

import logging
import math
import uuid
from collections import defaultdict, deque
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)


class SliSnapshotInput(BaseModel):
    """SLI snapshot received from telemetry-processor."""

    service: str = Field(min_length=1, max_length=80)
    window_count: int = Field(ge=0)
    error_count: int = Field(default=0, ge=0)
    error_rate: float = Field(ge=0.0)
    avg_latency_ms: float = Field(default=0.0, ge=0.0)
    p95_latency_ms: float = Field(ge=0.0)
    ai_spend_usd: float = Field(default=0.0, ge=0.0)
    error_budget_remaining: float = Field(default=1.0)
    burn_rate: float = Field(default=0.0)
    trace_id: str | None = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AnomalyDetectedEvent(BaseModel):
    """Anomaly detected event emitted to Incident Engine and Kafka."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    event_type: str = "anomaly.detected.v1"
    fingerprint: str
    service: str
    metric_name: Literal["error_rate", "p95_latency_ms", "ai_spend_usd"]
    observed_value: float
    baseline_value: float
    z_score: float
    severity: Literal["low", "medium", "high", "critical"]
    symptom_summary: str
    trace_id: str | None = None
    detected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class IncidentForwarder(Protocol):
    """Protocol for forwarding anomaly events to Incident Engine."""

    async def forward(self, event: AnomalyDetectedEvent) -> dict[str, Any] | None:
        """Send detected anomaly to incident engine."""


class HttpIncidentForwarder:
    """HTTP client sending anomaly events to services/incident-engine."""

    def __init__(self, incident_engine_url: str) -> None:
        self.base_url = incident_engine_url.rstrip("/")

    async def forward(self, event: AnomalyDetectedEvent) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.post(
                    f"{self.base_url}/api/v1/incidents/ingest-anomaly",
                    json=event.model_dump(mode="json"),
                )
            if res.status_code >= 400:
                logger.warning("Incident engine rejected anomaly: %s", res.text)
                return None
            return dict(res.json())
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to reach incident engine: %s", exc)
            return None


class AnomalyDetector:
    """Stateful rolling baseline + SLO threshold anomaly detector."""

    def __init__(
        self,
        *,
        baseline_window: int = 30,
        z_score_threshold: float = 2.5,
        error_rate_slo: float = 0.05,
        p95_latency_slo_ms: float = 800.0,
        ai_spend_slo_usd: float = 5.0,
    ) -> None:
        self.baseline_window = baseline_window
        self.z_score_threshold = z_score_threshold
        self.error_rate_slo = error_rate_slo
        self.p95_latency_slo_ms = p95_latency_slo_ms
        self.ai_spend_slo_usd = ai_spend_slo_usd
        self._history: dict[tuple[str, str], deque[float]] = defaultdict(
            lambda: deque(maxlen=self.baseline_window)
        )

    def _stats(self, key: tuple[str, str]) -> tuple[float, float, int]:
        vals = list(self._history.get(key, ()))
        if not vals:
            return 0.0, 0.0, 0
        mean = sum(vals) / len(vals)
        var = sum((v - mean) ** 2 for v in vals) / len(vals)
        return mean, math.sqrt(var), len(vals)

    def evaluate(self, snapshot: SliSnapshotInput) -> list[AnomalyDetectedEvent]:
        """Evaluate an SLI snapshot and return detected anomalies."""
        checks: list[
            tuple[
                Literal["error_rate", "p95_latency_ms", "ai_spend_usd"],
                float,
                float,
                float,
                str,
            ]
        ] = [
            (
                "error_rate",
                snapshot.error_rate,
                self.error_rate_slo,
                0.01,
                f"HTTP error rate {snapshot.error_rate:.1%} exceeded SLO "
                f"{self.error_rate_slo:.1%} on {snapshot.service}",
            ),
            (
                "p95_latency_ms",
                snapshot.p95_latency_ms,
                self.p95_latency_slo_ms,
                200.0,
                f"p95 latency {snapshot.p95_latency_ms:.1f}ms exceeded SLO "
                f"{self.p95_latency_slo_ms:.0f}ms on {snapshot.service}",
            ),
            (
                "ai_spend_usd",
                snapshot.ai_spend_usd,
                self.ai_spend_slo_usd,
                0.5,
                f"Rolling AI spend ${snapshot.ai_spend_usd:.2f} spiked on {snapshot.service}",
            ),
        ]

        anomalies: list[AnomalyDetectedEvent] = []
        for metric_name, observed, slo_limit, noise_floor, desc in checks:
            key = (snapshot.service, metric_name)
            mean, std, count = self._stats(key)
            z_score = 0.0
            if count >= 3:
                denom = max(std, noise_floor * 0.25, 1e-6)
                z_score = (observed - mean) / denom

            slo_breach = observed > slo_limit
            stat_breach = (
                count >= 3 and z_score >= self.z_score_threshold and observed > noise_floor
            )
            if slo_breach or stat_breach:
                effective_z = max(z_score, 3.0 if slo_breach else z_score)
                severity: Literal["low", "medium", "high", "critical"] = (
                    "critical"
                    if (metric_name == "error_rate" and observed >= slo_limit * 2)
                    or effective_z >= 5.0
                    else "high"
                )
                anomalies.append(
                    AnomalyDetectedEvent(
                        fingerprint=f"{snapshot.service}:{metric_name}",
                        service=snapshot.service,
                        metric_name=metric_name,
                        observed_value=round(observed, 6),
                        baseline_value=round(mean, 6),
                        z_score=round(effective_z, 3),
                        severity=severity,
                        symptom_summary=desc,
                        trace_id=snapshot.trace_id,
                    )
                )
            else:
                self._history[key].append(observed)

        return anomalies

    def baselines(self) -> dict[str, dict[str, float | int]]:
        """Expose current rolling baselines per service:metric."""
        out: dict[str, dict[str, float | int]] = {}
        for (svc, metric), _vals in sorted(self._history.items()):
            mean, std, count = self._stats((svc, metric))
            out[f"{svc}:{metric}"] = {
                "samples": count,
                "mean": round(mean, 6),
                "std": round(std, 6),
            }
        return out
