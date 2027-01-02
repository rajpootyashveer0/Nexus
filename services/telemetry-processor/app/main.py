"""FastAPI entrypoint and Kafka telemetry consumer for Telemetry Processor."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal

from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from fastapi import Depends, FastAPI, Response
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.logging import configure_logging
from app.processor import (
    AnomalyForwarder,
    HttpAnomalyForwarder,
    ServiceSliSnapshot,
    TelemetryEvent,
    TelemetryStore,
)
from app.telemetry import setup_telemetry

logger = logging.getLogger(__name__)


class IngestRequest(BaseModel):
    """Ingest one or more telemetry metric samples."""

    events: list[TelemetryEvent] = Field(min_length=1, max_length=500)


class IngestResponse(BaseModel):
    """Ingestion result with updated SLI snapshots and detected anomalies."""

    ingested: int
    snapshots: list[ServiceSliSnapshot]
    anomalies_triggered: list[dict[str, Any]] = Field(default_factory=list)


class InjectFaultRequest(BaseModel):
    """Inject synthetic telemetry fault events to verify self-healing pipeline."""

    service: str = Field(default="core-api", min_length=1, max_length=80)
    fault_type: Literal["latency_spike", "error_burst", "ai_spend_spike"] = "error_burst"
    count: int = Field(default=12, ge=3, le=100)


def build_fault_events(req: InjectFaultRequest) -> list[TelemetryEvent]:
    """Generate baseline or fault telemetry events for fault injection verification."""
    events: list[TelemetryEvent] = []
    trace_id = uuid.uuid4().hex
    for idx in range(req.count):
        if req.fault_type == "error_burst":
            events.append(
                TelemetryEvent(
                    service=req.service,
                    route="/api/v1/pages",
                    status_code=503,
                    latency_ms=145.0 + idx * 5,
                    error=True,
                    cost_usd=0.0,
                    trace_id=trace_id,
                )
            )
        elif req.fault_type == "latency_spike":
            events.append(
                TelemetryEvent(
                    service=req.service,
                    route="/api/v1/ai/chat",
                    status_code=200,
                    latency_ms=1450.0 + idx * 35,
                    error=False,
                    cost_usd=0.002,
                    trace_id=trace_id,
                )
            )
        else:
            events.append(
                TelemetryEvent(
                    service=req.service,
                    route="/api/v1/ai/agent/propose",
                    status_code=200,
                    latency_ms=220.0,
                    error=False,
                    cost_usd=1.25,
                    trace_id=trace_id,
                )
            )
    return events


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create configured Telemetry Processor FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    store = TelemetryStore(window_size=cfg.window_size, error_rate_slo=cfg.error_rate_slo)
    forwarder: AnomalyForwarder = HttpAnomalyForwarder(cfg.anomaly_service_url)

    def get_store() -> TelemetryStore:
        return app.state.telemetry_store  # type: ignore[no-any-return]

    def get_forwarder() -> AnomalyForwarder:
        return app.state.anomaly_forwarder  # type: ignore[no-any-return]

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.telemetry_store = store
        application.state.anomaly_forwarder = forwarder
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
        title="Nexus Telemetry Processor",
        version="0.1.0",
        description="Sliding-window SLI aggregation, Prometheus metrics, and anomaly forwarding.",
        lifespan=lifespan,
    )
    app.state.telemetry_store = store
    app.state.anomaly_forwarder = forwarder
    setup_telemetry(app, cfg)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/metrics")
    async def metrics(s: TelemetryStore = Depends(get_store)) -> Response:
        return Response(
            content=s.render_prometheus_metrics(), media_type="text/plain; version=0.0.4"
        )

    @app.get("/api/v1/telemetry/slis", response_model=list[ServiceSliSnapshot])
    async def list_slis(s: TelemetryStore = Depends(get_store)) -> list[ServiceSliSnapshot]:
        return s.list_snapshots()

    @app.post("/api/v1/telemetry/ingest", response_model=IngestResponse)
    async def ingest_telemetry(
        payload: IngestRequest,
        s: TelemetryStore = Depends(get_store),
        fwd: AnomalyForwarder = Depends(get_forwarder),
    ) -> IngestResponse:
        snapshots = s.ingest(payload.events)
        anomalies: list[dict[str, Any]] = []
        for snap in snapshots:
            found = await fwd.evaluate(snap)
            anomalies.extend(found)
        return IngestResponse(
            ingested=len(payload.events),
            snapshots=snapshots,
            anomalies_triggered=anomalies,
        )

    @app.post("/api/v1/telemetry/inject-fault", response_model=IngestResponse)
    async def inject_fault(
        payload: InjectFaultRequest,
        s: TelemetryStore = Depends(get_store),
        fwd: AnomalyForwarder = Depends(get_forwarder),
    ) -> IngestResponse:
        events = build_fault_events(payload)
        snapshots = s.ingest(events)
        anomalies: list[dict[str, Any]] = []
        for snap in snapshots:
            found = await fwd.evaluate(snap)
            anomalies.extend(found)
        return IngestResponse(
            ingested=len(events),
            snapshots=snapshots,
            anomalies_triggered=anomalies,
        )

    return app


async def _consume_loop(cfg: Settings, application: FastAPI) -> None:
    """Background Kafka loop reading nexus.telemetry.metrics and publishing aggregated SLIs."""
    consumer: AIOKafkaConsumer | None = None
    producer: AIOKafkaProducer | None = None
    while True:
        try:
            consumer = AIOKafkaConsumer(
                "nexus.telemetry.metrics",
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
            logger.info("Telemetry processor Kafka loop started")
            async for msg in consumer:
                event = TelemetryEvent(**dict(msg.value))
                snapshots = application.state.telemetry_store.ingest([event])
                for snap in snapshots:
                    await producer.send_and_wait(
                        "nexus.telemetry.aggregated", snap.model_dump(mode="json")
                    )
                    await application.state.anomaly_forwarder.evaluate(snap)
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("Telemetry Kafka loop error (retrying): %s", exc)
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
