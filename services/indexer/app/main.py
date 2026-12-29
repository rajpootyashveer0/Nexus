"""FastAPI health wrapper + background Kafka worker entrypoint for Nexus Indexer."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.embedder import create_embedder
from app.logging import configure_logging
from app.store import PostgresChunkStore
from app.telemetry import setup_telemetry
from app.worker import IndexerProcessor, KafkaWorkerRunner


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create Indexer service FastAPI app managing the Kafka worker lifecycle."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    store = PostgresChunkStore(
        database_url=cfg.database_url,
        opensearch_url=cfg.opensearch_url,
        opensearch_index=cfg.opensearch_index,
    )
    embedder = create_embedder(
        provider=cfg.embedding_provider,
        model=cfg.embedding_model,
        dim=cfg.embedding_dim,
        api_base=cfg.embedding_api_base,
        api_key=cfg.embedding_api_key,
    )
    processor = IndexerProcessor(store=store, embedder=embedder, settings=cfg)
    runner = KafkaWorkerRunner(processor=processor, settings=cfg)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        runner.start()
        yield
        await runner.stop()
        await store.close()

    app = FastAPI(title="Nexus Indexer Worker", version="0.1.0", lifespan=lifespan)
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
