"""Centralized LLM Router with response caching, per-tenant budgets, and usage events."""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Protocol

import httpx
from aiokafka import AIOKafkaProducer
from fastapi import HTTPException, status
from redis.asyncio import Redis

from app.config import Settings
from app.prompts import get_prompt

logger = logging.getLogger(__name__)

TOPIC_USAGE_LOGGED = "nexus.usage.logged"

MODEL_PRICING_PER_1K: dict[str, tuple[float, float]] = {
    "local-extractive-v1": (0.0005, 0.0015),
    "gpt-4o-mini": (0.00015, 0.0006),
    "gpt-4o": (0.0025, 0.01),
}


def estimate_tokens(text: str) -> int:
    """Approximate token count for budget pre-checks and local models."""
    return max(1, (len(text) + 3) // 4)


def compute_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    """Compute USD cost from model pricing table."""
    in_rate, out_rate = MODEL_PRICING_PER_1K.get(model, (0.001, 0.002))
    return round((prompt_tokens / 1000.0) * in_rate + (completion_tokens / 1000.0) * out_rate, 6)


class ResponseCache(Protocol):
    """Cache protocol for LLM completions."""

    async def get(self, key: str) -> str | None:
        """Retrieve cached response payload JSON."""

    async def set(self, key: str, value: str, ttl_seconds: int = 3600) -> None:
        """Store cached response payload JSON."""


class InMemoryResponseCache:
    """In-memory TTL response cache."""

    def __init__(self) -> None:
        self._items: dict[str, tuple[str, float]] = {}

    async def get(self, key: str) -> str | None:
        entry = self._items.get(key)
        if not entry:
            return None
        val, expires_at = entry
        if time.time() > expires_at:
            self._items.pop(key, None)
            return None
        return val

    async def set(self, key: str, value: str, ttl_seconds: int = 3600) -> None:
        self._items[key] = (value, time.time() + ttl_seconds)


class RedisResponseCache:
    """Redis-backed response cache with in-memory fallback on connection errors."""

    def __init__(self, redis_url: str) -> None:
        self.redis_url = redis_url
        self._client: Redis | None = None
        self._fallback = InMemoryResponseCache()

    async def _get_client(self) -> Redis | None:
        if self._client is None and self.redis_url:
            try:
                client = Redis.from_url(self.redis_url, decode_responses=True)
                await client.ping()
                self._client = client
            except Exception:
                return None
        return self._client

    async def get(self, key: str) -> str | None:
        client = await self._get_client()
        if client is not None:
            try:
                return await client.get(key)
            except Exception:
                pass
        return await self._fallback.get(key)

    async def set(self, key: str, value: str, ttl_seconds: int = 3600) -> None:
        client = await self._get_client()
        if client is not None:
            try:
                await client.set(key, value, ex=ttl_seconds)
                return
            except Exception:
                pass
        await self._fallback.set(key, value, ttl_seconds=ttl_seconds)


@dataclass
class TenantBudgetStatus:
    """Monthly AI budget status for an organization."""

    monthly_budget_usd: float
    current_spend_usd: float


class BudgetController(Protocol):
    """Per-tenant AI spend tracker and budget guard."""

    async def check_and_reserve(
        self,
        *,
        organization_id: str,
        estimated_cost_usd: float,
        auth_headers: dict[str, str],
    ) -> TenantBudgetStatus:
        """Raise 402 if spending would exceed the tenant's monthly AI budget."""

    async def record_spend(
        self,
        *,
        organization_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
        auth_headers: dict[str, str],
    ) -> None:
        """Record actual spend after completion."""


class InMemoryBudgetController:
    """Deterministic in-memory budget guard for unit tests."""

    def __init__(self, budgets: dict[str, float] | None = None) -> None:
        self.budgets: dict[str, float] = dict(budgets or {})
        self.spend: dict[str, float] = {}
        self.recorded_events: list[dict[str, Any]] = []

    async def check_and_reserve(
        self,
        *,
        organization_id: str,
        estimated_cost_usd: float,
        auth_headers: dict[str, str],
    ) -> TenantBudgetStatus:
        limit = self.budgets.get(organization_id, 25.0)
        spent = self.spend.get(organization_id, 0.0)
        if spent + estimated_cost_usd > limit:
            raise HTTPException(
                status_code=status.HTTP_402_PAYMENT_REQUIRED,
                detail=(
                    f"Organization AI monthly budget exceeded "
                    f"(${spent:.4f} / ${limit:.2f})"
                ),
            )
        return TenantBudgetStatus(monthly_budget_usd=limit, current_spend_usd=spent)

    async def record_spend(
        self,
        *,
        organization_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
        auth_headers: dict[str, str],
    ) -> None:
        self.spend[organization_id] = self.spend.get(organization_id, 0.0) + cost_usd
        self.recorded_events.append(
            {
                "organization_id": organization_id,
                "model": model,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
                "cost_usd": cost_usd,
                "latency_ms": latency_ms,
                "cached": cached,
            }
        )


class CoreApiBudgetController:
    """Queries Core API for org monthly budget and records usage when Kafka is off."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def check_and_reserve(
        self,
        *,
        organization_id: str,
        estimated_cost_usd: float,
        auth_headers: dict[str, str],
    ) -> TenantBudgetStatus:
        if not organization_id:
            return TenantBudgetStatus(monthly_budget_usd=25.0, current_spend_usd=0.0)

        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.get(
                    f"{self.settings.core_api_url.rstrip('/')}/api/v1/orgs/{organization_id}/ai-usage",
                    headers=auth_headers,
                )
            if res.status_code == 200:
                data = res.json()
                limit = float(data["monthly_budget_usd"])
                spent = float(data["current_month_spend_usd"])
                if spent + estimated_cost_usd > limit:
                    raise HTTPException(
                        status_code=status.HTTP_402_PAYMENT_REQUIRED,
                        detail=(
                            f"Organization AI monthly budget exceeded "
                            f"(${spent:.4f} / ${limit:.2f})"
                        ),
                    )
                return TenantBudgetStatus(monthly_budget_usd=limit, current_spend_usd=spent)
        except HTTPException:
            raise
        except Exception as exc:
            logger.warning("Budget check skipped due to Core API error: %s", exc)

        return TenantBudgetStatus(monthly_budget_usd=25.0, current_spend_usd=0.0)

    async def record_spend(
        self,
        *,
        organization_id: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
        auth_headers: dict[str, str],
    ) -> None:
        if not organization_id or self.settings.kafka_enabled:
            return
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(
                    f"{self.settings.core_api_url.rstrip('/')}/api/v1/orgs/{organization_id}/ai-usage",
                    headers=auth_headers,
                    json={
                        "model": model,
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "cost_usd": cost_usd,
                        "latency_ms": latency_ms,
                        "cached": cached,
                    },
                )
        except Exception as exc:
            logger.warning("Fallback Core API usage recording failed: %s", exc)


@dataclass(frozen=True)
class RouterResult:
    """Result returned by LLMRouter.complete."""

    content: str
    model: str
    prompt_version: str
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float
    latency_ms: float
    cached: bool


class UsagePublisher:
    """Publishes `usage.logged` events to Kafka when enabled."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._producer: AIOKafkaProducer | None = None
        self._hook: Callable[[dict[str, Any]], Awaitable[None]] | None = None

    def set_hook(self, hook: Callable[[dict[str, Any]], Awaitable[None]] | None) -> None:
        self._hook = hook

    async def start(self) -> None:
        if not self.settings.kafka_enabled or self._producer is not None:
            return
        producer = AIOKafkaProducer(
            bootstrap_servers=self.settings.kafka_bootstrap_servers,
            value_serializer=lambda v: json.dumps(v, default=str).encode("utf-8"),
        )
        try:
            await producer.start()
            self._producer = producer
        except Exception as exc:
            logger.warning("AI usage Kafka producer unavailable: %s", exc)

    async def stop(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def emit_usage(self, event: dict[str, Any]) -> None:
        if self._hook is not None:
            await self._hook(event)
        if not self.settings.kafka_enabled:
            return
        if self._producer is None:
            await self.start()
        if self._producer is None:
            return
        try:
            await self._producer.send_and_wait(TOPIC_USAGE_LOGGED, value=event)
        except Exception as exc:
            logger.warning("Failed emitting usage.logged event: %s", exc)


class LLMRouter:
    """Single router for all LLM calls with prompt versioning, caching, and budget stops."""

    def __init__(
        self,
        *,
        settings: Settings,
        cache: ResponseCache,
        budgets: BudgetController,
        usage_publisher: UsagePublisher,
    ) -> None:
        self.settings = settings
        self.cache = cache
        self.budgets = budgets
        self.usage_publisher = usage_publisher

    def select_model(self, tier: str) -> str:
        """Select concrete model ID based on configuration and tier."""
        if self.settings.llm_provider == "openai" and self.settings.llm_api_key:
            return self.settings.llm_model
        _ = tier
        return self.settings.llm_model or "local-extractive-v1"

    def _build_cache_key(
        self,
        *,
        prompt_id: str,
        model: str,
        scope_key: str,
        user_input: str,
    ) -> str:
        digest = hashlib.sha256(
            f"{prompt_id}\n{model}\n{scope_key}\n{user_input.strip()}".encode()
        ).hexdigest()
        return f"nexus:ai:cache:{digest}"

    async def complete(
        self,
        *,
        prompt_id: str,
        user_input: str,
        organization_id: str,
        user_id: str,
        scope_key: str,
        auth_headers: dict[str, str],
        local_fn: Callable[[], str],
    ) -> RouterResult:
        """Execute cached, budget-checked LLM completion and emit usage.logged."""
        template = get_prompt(prompt_id)
        model = self.select_model(template.tier)
        cache_key = self._build_cache_key(
            prompt_id=template.id,
            model=model,
            scope_key=scope_key,
            user_input=user_input,
        )

        started = time.perf_counter()
        cached_raw = await self.cache.get(cache_key)
        if cached_raw is not None:
            latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
            payload = json.loads(cached_raw)
            p_tok = int(payload["prompt_tokens"])
            c_tok = int(payload["completion_tokens"])
            await self._record_and_emit(
                organization_id=organization_id,
                user_id=user_id,
                operation=template.name,
                model=model,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                cost_usd=0.0,
                latency_ms=latency_ms,
                cached=True,
                auth_headers=auth_headers,
            )
            return RouterResult(
                content=str(payload["content"]),
                model=model,
                prompt_version=template.id,
                prompt_tokens=p_tok,
                completion_tokens=c_tok,
                estimated_cost_usd=0.0,
                latency_ms=latency_ms,
                cached=True,
            )

        prompt_tokens = estimate_tokens(template.system_prompt + "\n" + user_input)
        est_cost = compute_cost_usd(model, prompt_tokens, 160)
        await self.budgets.check_and_reserve(
            organization_id=organization_id,
            estimated_cost_usd=est_cost,
            auth_headers=auth_headers,
        )

        if self.settings.llm_provider == "openai" and self.settings.llm_api_key:
            async with httpx.AsyncClient(timeout=30.0) as client:
                res = await client.post(
                    f"{self.settings.llm_api_base.rstrip('/')}/chat/completions",
                    headers={"Authorization": f"Bearer {self.settings.llm_api_key}"},
                    json={
                        "model": model,
                        "messages": [
                            {"role": "system", "content": template.system_prompt},
                            {"role": "user", "content": user_input},
                        ],
                        "temperature": 0.15,
                    },
                )
                res.raise_for_status()
                body = res.json()
                content = str(body["choices"][0]["message"]["content"])
                usage = body.get("usage", {})
                prompt_tokens = int(usage.get("prompt_tokens", prompt_tokens))
                completion_tokens = int(
                    usage.get("completion_tokens", estimate_tokens(content))
                )
        else:
            content = local_fn()
            completion_tokens = estimate_tokens(content)

        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        actual_cost = compute_cost_usd(model, prompt_tokens, completion_tokens)

        await self.cache.set(
            cache_key,
            json.dumps(
                {
                    "content": content,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                }
            ),
        )
        await self._record_and_emit(
            organization_id=organization_id,
            user_id=user_id,
            operation=template.name,
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            cost_usd=actual_cost,
            latency_ms=latency_ms,
            cached=False,
            auth_headers=auth_headers,
        )

        return RouterResult(
            content=content,
            model=model,
            prompt_version=template.id,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            estimated_cost_usd=actual_cost,
            latency_ms=latency_ms,
            cached=False,
        )

    async def _record_and_emit(
        self,
        *,
        organization_id: str,
        user_id: str,
        operation: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        cached: bool,
        auth_headers: dict[str, str],
    ) -> None:
        if organization_id:
            await self.budgets.record_spend(
                organization_id=organization_id,
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                cached=cached,
                auth_headers=auth_headers,
            )
            await self.usage_publisher.emit_usage(
                {
                    "event_id": str(uuid.uuid4()),
                    "event_type": "usage.logged",
                    "schema_version": "1.0",
                    "occurred_at": datetime.now(UTC).isoformat(),
                    "organization_id": organization_id,
                    "user_id": user_id,
                    "operation": operation,
                    "model": model,
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "estimated_cost_usd": cost_usd,
                    "latency_ms": latency_ms,
                    "cached": cached,
                }
            )
