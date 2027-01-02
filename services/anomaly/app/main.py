"""FastAPI entrypoint and Kafka anomaly detector consumer."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from fastapi import Depends, FastAPI
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.detector import (
    AnomalyDetectedEvent,
    AnomalyDetector,
    HttpIncidentForwarder,
    IncidentForwarder,
    SliSnapshotInput,
)
from app.logging import configure_logging
from app.telemetry import setup_telemetry

logger = logging.getLogger(__name__)


class EvaluateResponse(BaseModel):
    """Anomaly evaluation response."""

    service: str
    anomalies: list[AnomalyDetectedEvent]
    incidents: list[dict[str, Any]] = Field(default_factory=list)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create configured Anomaly Detector FastAPI app."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    detector = AnomalyDetector(
        baseline_window=cfg.baseline_window,
        z_score_threshold=cfg.z_score_threshold,
        error_rate_slo=cfg.error_rate_slo,
        p95_latency_slo_ms=cfg.p95_latency_slo_ms,
        ai_spend_slo_usd=cfg.ai_spend_slo_usd,
    )
    forwarder: IncidentForwarder = HttpIncidentForwarder(cfg.incident_engine_url)

    def get_detector() -> AnomalyDetector:
        return app.state.detector  # type: ignore[no-any-return]

    def get_forwarder() -> IncidentForwarder:
        return app.state.incident_forwarder  # type: ignore[no-any-return]

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.detector = detector
        application.state.incident_forwarder = forwarder
        task: asyncio.Task[None] | None = None
        if cfg.kafka_enabled:
            task = asyncio.create_task(_consume_loop(cfg, application))
        yield
        if task:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    app = FastAPI(
        title="Nexus Anomaly Detector",
        version="0.1.0",
        description="Detects latency, error-rate, and LLM spend anomalies over SLI streams.",
        lifespan=lifespan,
    )
    app.state.detector = detector
    app.state.incident_forwarder = forwarder
    setup_telemetry(app, cfg)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/api/v1/anomaly/baselines")
    async def list_baselines(
        det: AnomalyDetector = Depends(get_detector),
    ) -> dict[str, dict[str, float | int]]:
        return det.baselines()

    @app.post("/api/v1/anomaly/evaluate", response_model=EvaluateResponse)
    async def evaluate_snapshot(
        payload: SliSnapshotInput,
        det: AnomalyDetector = Depends(get_detector),
        fwd: IncidentForwarder = Depends(get_forwarder),
    ) -> EvaluateResponse:
        anomalies = det.evaluate(payload)
        incidents: list[dict[str, Any]] = []
        for event in anomalies:
            inc = await fwd.forward(event)
            if inc is not None:
                incidents.append(inc)
        return EvaluateResponse(
            service=payload.service,
            anomalies=anomalies,
            incidents=incidents,
        )

    return app


async def _consume_loop(cfg: Settings, application: FastAPI) -> None:
    """Background Kafka loop reading nexus.telemetry.aggregated and emitting anomalies."""
    consumer: AIOKafkaConsumer | None = None
    producer: AIOKafkaProducer | None = None
    while True:
        try:
            consumer = AIOKafkaConsumer(
                "nexus.telemetry.aggregated",
                bootstrap_servers=cfg.kafka_bootstrap_servers,
                group_id=cfg.kafka_group_id,
                auto_offset_reset="latest",
                enable_auto_commit=True,
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")),
            )
            producer = AIOKafkaProducer(
                bootstrap_servers=cfg.kafka_bootstrap_servers,
                value_serializer=lambda val: json.dumps(val, default=str).encode("utf-8"),
            )
            await consumer.start()
            await producer.start()
            logger.info("Anomaly detector Kafka loop started")
            async for msg in consumer:
                snap = SliSnapshotInput(**dict(msg.value))
                anomalies = application.state.detector.evaluate(snap)
                for ev in anomalies:
                    await producer.send_and_wait(
                        "nexus.anomaly.detected", ev.model_dump(mode="json")
                    )
                    await application.state.incident_forwarder.forward(ev)
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("Anomaly Kafka loop error (retrying): %s", exc)
            await asyncio.sleep(5.0)
        finally:
            if consumer:
                try:
                    await consumer.stop()
                except Exception:  # noqa: BLE001
                    pass
            if producer:
                try:
                    await producer.stop()
                except Exception:  # noqa: BLE001
                    pass


app = create_app()
