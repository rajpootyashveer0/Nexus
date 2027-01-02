"""FastAPI entrypoint and Kafka anomaly consumer for Incident Engine."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from aiokafka import AIOKafkaConsumer
from fastapi import Depends, FastAPI, HTTPException, status
from pydantic import BaseModel

from app.config import Settings, get_settings
from app.logging import configure_logging
from app.runbook_rag import RunbookRagEngine
from app.store import (
    AnomalyInput,
    HttpRemediatorClient,
    IncidentRecord,
    IncidentStore,
    InMemoryIncidentStore,
    PostgresIncidentStore,
    RemediatorClient,
    process_anomaly,
)
from app.telemetry import setup_telemetry

logger = logging.getLogger(__name__)


class IngestAnomalyResponse(BaseModel):
    """Result of grouping or creating an incident from an anomaly event."""

    incident: IncidentRecord
    grouped: bool
    created: bool


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create configured Incident Engine FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    store: IncidentStore = (
        PostgresIncidentStore(cfg.database_url)
        if cfg.database_url
        else InMemoryIncidentStore()
    )
    rag = RunbookRagEngine(cfg.runbooks_dir)
    remediator: RemediatorClient = HttpRemediatorClient(
        cfg.remediator_url, cfg.internal_auth_secret
    )

    def get_store() -> IncidentStore:
        return app.state.incident_store  # type: ignore[no-any-return]

    def get_rag() -> RunbookRagEngine:
        return app.state.rag_engine  # type: ignore[no-any-return]

    def get_remediator() -> RemediatorClient:
        return app.state.remediator_client  # type: ignore[no-any-return]

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.incident_store = store
        application.state.rag_engine = rag
        application.state.remediator_client = remediator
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
        if isinstance(application.state.incident_store, PostgresIncidentStore):
            await application.state.incident_store.close()

    app = FastAPI(
        title="Nexus Incident Engine",
        version="0.1.0",
        description="Alert grouping, Markdown runbook RAG, and remediation proposal synthesis.",
        lifespan=lifespan,
    )
    app.state.incident_store = store
    app.state.rag_engine = rag
    app.state.remediator_client = remediator
    setup_telemetry(app, cfg)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/api/v1/incidents", response_model=list[IncidentRecord])
    async def list_incidents(s: IncidentStore = Depends(get_store)) -> list[IncidentRecord]:
        return await s.list_incidents()

    @app.get("/api/v1/incidents/runbooks")
    async def list_runbooks(engine: RunbookRagEngine = Depends(get_rag)) -> list[dict[str, Any]]:
        return [
            {
                "source": rb.source,
                "title": rb.title,
                "recommended_action": rb.recommended_action,
            }
            for rb in engine.runbooks
        ]

    @app.get("/api/v1/incidents/{incident_id}", response_model=IncidentRecord)
    async def get_incident(
        incident_id: str, s: IncidentStore = Depends(get_store)
    ) -> IncidentRecord:
        inc = await s.get_incident(incident_id)
        if not inc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found")
        return inc

    @app.post("/api/v1/incidents/ingest-anomaly", response_model=IngestAnomalyResponse)
    async def ingest_anomaly(
        payload: AnomalyInput,
        s: IncidentStore = Depends(get_store),
        engine: RunbookRagEngine = Depends(get_rag),
        rem: RemediatorClient = Depends(get_remediator),
    ) -> IngestAnomalyResponse:
        inc, created = await process_anomaly(payload, store=s, rag=engine, remediator=rem)
        return IngestAnomalyResponse(incident=inc, grouped=not created, created=created)

    @app.post("/api/v1/incidents/{incident_id}/mitigate", response_model=IncidentRecord)
    async def mark_mitigated(
        incident_id: str, s: IncidentStore = Depends(get_store)
    ) -> IncidentRecord:
        inc = await s.update_status(incident_id, "mitigated")
        if not inc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found")
        return inc

    @app.post("/api/v1/incidents/{incident_id}/resolve", response_model=IncidentRecord)
    async def resolve_incident(
        incident_id: str, s: IncidentStore = Depends(get_store)
    ) -> IncidentRecord:
        inc = await s.update_status(incident_id, "resolved")
        if not inc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Incident not found")
        return inc

    return app


async def _consume_loop(cfg: Settings, application: FastAPI) -> None:
    """Background Kafka loop consuming nexus.anomaly.detected events."""
    consumer: AIOKafkaConsumer | None = None
    while True:
        try:
            consumer = AIOKafkaConsumer(
                "nexus.anomaly.detected",
                bootstrap_servers=cfg.kafka_bootstrap_servers,
                group_id=cfg.kafka_group_id,
                auto_offset_reset="latest",
                enable_auto_commit=True,
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")),
            )
            await consumer.start()
            logger.info("Incident engine Kafka loop started")
            async for msg in consumer:
                event = AnomalyInput(**dict(msg.value))
                await process_anomaly(
                    event,
                    store=application.state.incident_store,
                    rag=application.state.rag_engine,
                    remediator=application.state.remediator_client,
                )
        except asyncio.CancelledError:
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("Incident engine Kafka loop error (retrying): %s", exc)
            await asyncio.sleep(5.0)
        finally:
            if consumer:
                try:
                    await consumer.stop()
                except Exception:  # noqa: BLE001
                    pass


app = create_app()
