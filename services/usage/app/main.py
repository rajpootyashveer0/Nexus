"""FastAPI entrypoint for Nexus Usage & Cost Aggregator."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.aggregator import KafkaUsageRunner, PostgresUsageStore, UsageProcessor
from app.config import Settings, get_settings
from app.logging import configure_logging
from app.telemetry import setup_telemetry


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build Usage service FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    store = PostgresUsageStore(database_url=cfg.database_url, redis_url=cfg.redis_url)
    processor = UsageProcessor(store=store)
    runner = KafkaUsageRunner(processor=processor, settings=cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runner.start()
        yield
        await runner.stop()
        await store.close()

    app = FastAPI(title="Nexus Usage Aggregator", version="0.1.0", lifespan=lifespan)
    setup_telemetry(app, cfg)

    @app.get("/healthz")
    async def healthz() -> dict[str, object]:
        return {
            "status": "ok",
            "kafka_connected": runner.connected,
            "processed_events": processor.processed_count,
        }

    @app.get("/readyz")
    async def readyz() -> dict[str, object]:
        return {"status": "ready", "kafka_connected": runner.connected}

    return app


app = create_app()
