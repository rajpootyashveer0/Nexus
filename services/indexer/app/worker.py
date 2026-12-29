"""Kafka consumer and event processor for Nexus Indexer Worker."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from typing import Any

from aiokafka import AIOKafkaConsumer
from opentelemetry import trace

from app.chunker import chunk_document
from app.config import Settings
from app.embedder import Embedder
from app.store import ChunkRecord, ChunkStore

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("nexus-indexer")

TOPICS = ["nexus.page.updated", "nexus.page.shared", "nexus.index.requested"]


class IndexerProcessor:
    """Processes Kafka page events into ACL-tagged vector + keyword chunks."""

    def __init__(self, store: ChunkStore, embedder: Embedder, settings: Settings) -> None:
        self.store = store
        self.embedder = embedder
        self.settings = settings
        self.processed_count = 0

    async def handle_event(self, payload: dict[str, Any]) -> None:
        """Dispatch a single decoded event payload."""
        event_type = payload.get("event_type")
        with tracer.start_as_current_span(f"indexer.handle.{event_type}"):
            if event_type == "page.updated":
                await self._handle_page_updated(payload)
            elif event_type == "page.shared":
                await self._handle_page_shared(payload)
            elif event_type == "index.requested":
                await self._handle_index_requested(payload)
            else:
                logger.warning("Ignoring unknown event_type: %s", event_type)
                return
            self.processed_count += 1

    async def _handle_page_updated(self, event: dict[str, Any]) -> None:
        page_id = str(event["page_id"])
        if bool(event.get("is_archived")):
            await self.store.delete_page_chunks(page_id)
            return

        title = str(event["title"])
        content_text = str(event.get("content_text", ""))
        acl_tags = [str(t) for t in event.get("acl_tags", [])]
        org_id = str(event["organization_id"])
        ws_id = str(event["workspace_id"])
        version = int(event.get("version", 1))

        text_chunks = chunk_document(
            title,
            content_text,
            chunk_size=self.settings.chunk_size,
            overlap=self.settings.chunk_overlap,
        )
        inputs = [f"{title}\n{c.heading}\n{c.text}" for c in text_chunks]
        vectors = await self.embedder.embed(inputs)

        records = [
            ChunkRecord(
                id=str(uuid.uuid5(uuid.NAMESPACE_URL, f"nexus:{page_id}:{c.chunk_index}")),
                organization_id=org_id,
                workspace_id=ws_id,
                page_id=page_id,
                chunk_index=c.chunk_index,
                heading=c.heading,
                page_title=title,
                chunk_text=c.text,
                acl_tags=acl_tags,
                embedding=vec,
                page_version=version,
            )
            for c, vec in zip(text_chunks, vectors, strict=True)
        ]
        await self.store.upsert_page_chunks(page_id, records)
        logger.info("Indexed %d chunks for page %s (v%d)", len(records), page_id, version)

    async def _handle_page_shared(self, event: dict[str, Any]) -> None:
        page_id = str(event["page_id"])
        acl_tags = [str(t) for t in event.get("acl_tags", [])]
        await self.store.update_page_acl_tags(page_id, acl_tags)
        logger.info("Updated ACL tags for page %s (%d tags)", page_id, len(acl_tags))

    async def _handle_index_requested(self, event: dict[str, Any]) -> None:
        page_id = str(event["page_id"])
        page = await self.store.load_page_for_reindex(page_id)
        if page is None:
            logger.warning("Reindex skipped; page %s not found", page_id)
            return
        await self._handle_page_updated(page)


class KafkaWorkerRunner:
    """Background asyncio runner polling Kafka topics with graceful reconnect."""

    def __init__(self, processor: IndexerProcessor, settings: Settings) -> None:
        self.processor = processor
        self.settings = settings
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    def start(self) -> None:
        """Launch the consumer background task."""
        if self.settings.kafka_enabled and self._task is None:
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """Signal consumer loop to exit cleanly."""
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            consumer = AIOKafkaConsumer(
                *TOPICS,
                bootstrap_servers=self.settings.kafka_bootstrap_servers,
                group_id=self.settings.kafka_group_id,
                auto_offset_reset="earliest",
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")),
            )
            try:
                await consumer.start()
                self.connected = True
                logger.info("Indexer Kafka consumer connected to %s", TOPICS)
                while not self._stop_event.is_set():
                    batch = await consumer.getmany(timeout_ms=500)
                    for _tp, messages in batch.items():
                        for msg in messages:
                            await self.processor.handle_event(msg.value)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                logger.warning("Indexer Kafka loop error; retrying in 3s: %s", exc)
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=3.0)
                except TimeoutError:
                    pass
            finally:
                self.connected = False
                try:
                    await consumer.stop()
                except Exception:
                    pass
