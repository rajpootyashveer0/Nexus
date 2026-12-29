"""Kafka event producer for asynchronous indexing and permission propagation."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from aiokafka import AIOKafkaProducer

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

TOPIC_PAGE_UPDATED = "nexus.page.updated"
TOPIC_PAGE_SHARED = "nexus.page.shared"
TOPIC_INDEX_REQUESTED = "nexus.index.requested"


class EventBus:
    """Async Kafka producer with safe fallback when disabled or unavailable."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._producer: AIOKafkaProducer | None = None
        self._test_hook: Callable[[str, dict[str, Any]], Awaitable[None]] | None = None

    def set_test_hook(
        self, hook: Callable[[str, dict[str, Any]], Awaitable[None]] | None
    ) -> None:
        """Attach an async callback to observe emitted events during tests."""
        self._test_hook = hook

    async def start(self) -> None:
        """Start the Kafka producer if Kafka is enabled."""
        if not self.settings.kafka_enabled or self._producer is not None:
            return
        producer = AIOKafkaProducer(
            bootstrap_servers=self.settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, default=str).encode("utf-8"),
            key_serializer=lambda k: k.encode("utf-8") if isinstance(k, str) else k,
        )
        try:
            await producer.start()
            self._producer = producer
            logger.info("Kafka producer started (%s)", self.settings.kafka_bootstrap_servers)
        except Exception as exc:
            logger.warning("Kafka unavailable on startup; continuing degraded: %s", exc)

    async def stop(self) -> None:
        """Flush and stop the Kafka producer."""
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish(self, topic: str, key: str, payload: dict[str, Any]) -> None:
        """Publish an event without blocking or failing user-facing HTTP writes."""
        if self._test_hook is not None:
            await self._test_hook(topic, payload)

        if not self.settings.kafka_enabled:
            return

        if self._producer is None:
            await self.start()
        if self._producer is None:
            logger.warning("Skipped publishing to %s: Kafka producer not connected", topic)
            return

        try:
            await self._producer.send_and_wait(topic, key=key, value=payload)
        except Exception as exc:
            logger.error("Failed publishing event to %s: %s", topic, exc)

    async def emit_page_updated(
        self,
        *,
        organization_id: uuid.UUID,
        workspace_id: uuid.UUID,
        page_id: uuid.UUID,
        title: str,
        content_text: str,
        version: int,
        is_archived: bool,
        acl_tags: list[str],
        actor_id: uuid.UUID,
    ) -> None:
        """Emit a v1 page.updated event."""
        payload = {
            "event_id": str(uuid.uuid4()),
            "event_type": "page.updated",
            "schema_version": "1.0",
            "occurred_at": datetime.now(UTC).isoformat(),
            "organization_id": str(organization_id),
            "workspace_id": str(workspace_id),
            "page_id": str(page_id),
            "title": title,
            "content_text": content_text,
            "version": version,
            "is_archived": is_archived,
            "acl_tags": acl_tags,
            "actor_id": str(actor_id),
        }
        await self.publish(TOPIC_PAGE_UPDATED, str(page_id), payload)

    async def emit_page_shared(
        self,
        *,
        organization_id: uuid.UUID,
        workspace_id: uuid.UUID,
        page_id: uuid.UUID,
        shared_with_user_id: uuid.UUID,
        share_role: str,
        acl_tags: list[str],
        actor_id: uuid.UUID,
    ) -> None:
        """Emit a v1 page.shared event."""
        payload = {
            "event_id": str(uuid.uuid4()),
            "event_type": "page.shared",
            "schema_version": "1.0",
            "occurred_at": datetime.now(UTC).isoformat(),
            "organization_id": str(organization_id),
            "workspace_id": str(workspace_id),
            "page_id": str(page_id),
            "shared_with_user_id": str(shared_with_user_id),
            "share_role": share_role,
            "acl_tags": acl_tags,
            "actor_id": str(actor_id),
        }
        await self.publish(TOPIC_PAGE_SHARED, str(page_id), payload)

    async def emit_index_requested(
        self,
        *,
        organization_id: uuid.UUID,
        workspace_id: uuid.UUID,
        page_id: uuid.UUID,
        reason: str,
        actor_id: uuid.UUID,
    ) -> None:
        """Emit a v1 index.requested event."""
        payload = {
            "event_id": str(uuid.uuid4()),
            "event_type": "index.requested",
            "schema_version": "1.0",
            "occurred_at": datetime.now(UTC).isoformat(),
            "organization_id": str(organization_id),
            "workspace_id": str(workspace_id),
            "page_id": str(page_id),
            "reason": reason,
            "actor_id": str(actor_id),
        }
        await self.publish(TOPIC_INDEX_REQUESTED, str(page_id), payload)


event_bus = EventBus()


def get_event_bus() -> EventBus:
    """Return global EventBus instance."""
    return event_bus
