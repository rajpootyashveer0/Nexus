"""Usage event aggregation into PostgreSQL `ai_usage_daily` and Redis spend counters."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

import asyncpg
from aiokafka import AIOKafkaConsumer
from opentelemetry import trace
from redis.asyncio import Redis

from app.config import Settings

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("nexus-usage")

TOPIC_USAGE_LOGGED = "nexus.usage.logged"


@dataclass
class UsageAggregate:
    """Aggregated usage row."""

    organization_id: str
    usage_date: date
    model: str
    request_count: int = 0
    cache_hits: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_cost_usd: float = 0.0
    total_latency_ms: float = 0.0


class UsageStore(Protocol):
    """Persistence interface for aggregated usage metrics."""

    async def record_event(
        self,
        *,
        organization_id: str,
        usage_date: date,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
    ) -> None:
        """Upsert daily usage metrics and update monthly spend counter."""


class PostgresUsageStore:
    """PostgreSQL + Redis usage store."""

    def __init__(self, database_url: str, redis_url: str) -> None:
        self.database_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
        self.redis_url = redis_url
        self._pool: asyncpg.Pool | None = None
        self._redis: Redis | None = None

    async def connect(self) -> None:
        """Initialize database pool and optional Redis client."""
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=5)
        if self._redis is None and self.redis_url:
            try:
                client = Redis.from_url(self.redis_url, decode_responses=True)
                await client.ping()
                self._redis = client
            except Exception as exc:
                logger.warning("Redis unavailable in usage aggregator: %s", exc)

    async def close(self) -> None:
        """Close connections."""
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def record_event(
        self,
        *,
        organization_id: str,
        usage_date: date,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
    ) -> None:
        """Atomically upsert daily aggregate in PostgreSQL and increment Redis monthly spend."""
        await self.connect()
        assert self._pool is not None
        org_uuid = uuid.UUID(organization_id)
        cache_inc = 1 if cached else 0

        async with self._pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO ai_usage_daily (
                    id, organization_id, usage_date, model,
                    request_count, cache_hits, prompt_tokens, completion_tokens,
                    total_cost_usd, total_latency_ms
                ) VALUES (
                    $1, $2, $3, $4,
                    1, $5, $6, $7,
                    $8, $9
                )
                ON CONFLICT (organization_id, usage_date, model)
                DO UPDATE SET
                    request_count = ai_usage_daily.request_count + 1,
                    cache_hits = ai_usage_daily.cache_hits + EXCLUDED.cache_hits,
                    prompt_tokens = ai_usage_daily.prompt_tokens + EXCLUDED.prompt_tokens,
                    completion_tokens = (
                        ai_usage_daily.completion_tokens + EXCLUDED.completion_tokens
                    ),
                    total_cost_usd = ai_usage_daily.total_cost_usd + EXCLUDED.total_cost_usd,
                    total_latency_ms = ai_usage_daily.total_latency_ms + EXCLUDED.total_latency_ms
                """,
                uuid.uuid4(),
                org_uuid,
                usage_date,
                model,
                cache_inc,
                prompt_tokens,
                completion_tokens,
                cost_usd,
                latency_ms,
            )

        if self._redis is not None and cost_usd > 0.0:
            month_key = f"nexus:ai:spend:{organization_id}:{usage_date.strftime('%Y-%m')}"
            await self._redis.incrbyfloat(month_key, cost_usd)
            await self._redis.expire(month_key, 60 * 60 * 24 * 35)


class InMemoryUsageStore:
    """In-memory UsageStore for unit tests."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, date, str], UsageAggregate] = {}

    async def record_event(
        self,
        *,
        organization_id: str,
        usage_date: date,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
    ) -> None:
        key = (organization_id, usage_date, model)
        agg = self.rows.get(key)
        if agg is None:
            agg = UsageAggregate(
                organization_id=organization_id, usage_date=usage_date, model=model
            )
            self.rows[key] = agg
        agg.request_count += 1
        if cached:
            agg.cache_hits += 1
        agg.prompt_tokens += prompt_tokens
        agg.completion_tokens += completion_tokens
        agg.total_cost_usd += cost_usd
        agg.total_latency_ms += latency_ms


class UsageProcessor:
    """Processes `usage.logged` events into UsageStore."""

    def __init__(self, store: UsageStore) -> None:
        self.store = store
        self.processed_count = 0

    async def handle_event(self, payload: dict[str, Any]) -> None:
        """Validate and aggregate a single usage.logged payload."""
        if payload.get("event_type") != "usage.logged":
            return

        with tracer.start_as_current_span("usage.handle_event"):
            occurred_raw = str(payload.get("occurred_at") or "")
            try:
                usage_date = datetime.fromisoformat(occurred_raw.replace("Z", "+00:00")).date()
            except ValueError:
                usage_date = datetime.now(UTC).date()

            await self.store.record_event(
                organization_id=str(payload["organization_id"]),
                usage_date=usage_date,
                model=str(payload["model"]),
                prompt_tokens=int(payload.get("prompt_tokens", 0)),
                completion_tokens=int(payload.get("completion_tokens", 0)),
                cost_usd=float(payload.get("estimated_cost_usd", 0.0)),
                latency_ms=float(payload.get("latency_ms", 0.0)),
                cached=bool(payload.get("cached", False)),
            )
            self.processed_count += 1


class KafkaUsageRunner:
    """Background asyncio runner consuming `nexus.usage.logged` from Kafka."""

    def __init__(self, processor: UsageProcessor, settings: Settings) -> None:
        self.processor = processor
        self.settings = settings
        self._stop_event = asyncio.Event()
        self._task: asyncio.Task[None] | None = None
        self.connected = False

    def start(self) -> None:
        """Start background consumer task."""
        if self.settings.kafka_enabled and self._task is None:
            self._task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """Stop background consumer task."""
        self._stop_event.set()
        if self._task is not None:
            await self._task
            self._task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            consumer = AIOKafkaConsumer(
                TOPIC_USAGE_LOGGED,
                bootstrap_servers=self.settings.kafka_bootstrap_servers,
                group_id=self.settings.kafka_group_id,
                auto_offset_reset="earliest",
                value_deserializer=lambda raw: json.loads(raw.decode("utf-8")),
            )
            try:
                await consumer.start()
                self.connected = True
                while not self._stop_event.is_set():
                    batch = await consumer.getmany(timeout_ms=500)
                    for _tp, messages in batch.items():
                        for msg in messages:
                            await self.processor.handle_event(msg.value)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self.connected = False
                logger.warning("Usage Kafka loop error; retrying in 3s: %s", exc)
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
