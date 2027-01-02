"""Allowlisted remediation executor, storage (in-memory & Postgres), and audit publisher."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from typing import Any, Protocol

import asyncpg
import httpx
import redis.asyncio as aioredis
from aiokafka import AIOKafkaProducer
from opentelemetry import trace
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

ALLOWLISTED_ACTIONS = frozenset({"rollback", "scale", "cache_flush", "feature_flag_off"})


class RemediationProposalRecord(BaseModel):
    """Pending or completed remediation proposal."""

    id: str
    incident_id: str
    action: str
    target_service: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    status: str = "pending"
    proposed_by: str = "incident-engine"
    approved_by_email: str | None = None
    approved_at: datetime | None = None
    executed_at: datetime | None = None
    result_summary: str = ""
    created_at: datetime


class RemediationAuditRecord(BaseModel):
    """Immutable audit log entry."""

    id: str
    proposal_id: str
    incident_id: str
    action: str
    target_service: str
    actor_email: str
    outcome: str
    details: dict[str, Any] = Field(default_factory=dict)
    trace_id: str | None = None
    created_at: datetime


class ExecutionDriver(Protocol):
    """Pluggable driver executing strictly allowlisted actions."""

    async def execute(
        self, *, action: str, target_service: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        """Execute allowlisted action safely and return details."""


class SafeRemediationDriver:
    """Executes cache_flush/feature_flag_off in Redis and records scale/rollback state."""

    def __init__(self, redis_url: str = "") -> None:
        self.redis_url = redis_url
        self._redis: aioredis.Redis | None = None
        self.history: list[dict[str, Any]] = []

    async def _get_redis(self) -> aioredis.Redis | None:
        if not self.redis_url:
            return None
        if self._redis is None:
            self._redis = aioredis.from_url(self.redis_url, decode_responses=True)
        return self._redis

    async def execute(
        self, *, action: str, target_service: str, parameters: dict[str, Any]
    ) -> dict[str, Any]:
        if action not in ALLOWLISTED_ACTIONS:
            raise ValueError(f"Action '{action}' is not in allowlist")

        details: dict[str, Any] = {
            "action": action,
            "target_service": target_service,
            "parameters": parameters,
            "mode": "dry-run",
        }
        client = await self._get_redis()
        if action == "cache_flush":
            prefix = str(parameters.get("key_prefix", "nexus:ai:cache:*"))
            deleted = 0
            if client is not None:
                try:
                    keys = [k async for k in client.scan_iter(match=prefix, count=200)]
                    if keys:
                        deleted = int(await client.delete(*keys))
                    details["mode"] = "redis"
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Redis cache_flush fallback (%s): %s", prefix, exc)
            details["keys_deleted"] = deleted
            details["summary"] = f"Flushed {deleted} cache keys matching {prefix}."
        elif action == "feature_flag_off":
            flag_name = str(parameters.get("flag_name", "ai_expensive_models"))
            if client is not None:
                try:
                    await client.set(f"nexus:flag:{flag_name}", "off")
                    details["mode"] = "redis"
                except Exception as exc:  # noqa: BLE001
                    logger.warning("Redis feature_flag_off fallback (%s): %s", flag_name, exc)
            details["flag_name"] = flag_name
            details["flag_state"] = "off"
            details["summary"] = f"Disabled feature flag '{flag_name}' on {target_service}."
        elif action == "scale":
            replicas = int(parameters.get("replicas", 3))
            if client is not None:
                try:
                    await client.set(f"nexus:workload:{target_service}:replicas", str(replicas))
                    details["mode"] = "control-plane"
                except Exception:  # noqa: BLE001
                    pass
            details["replicas"] = replicas
            details["summary"] = f"Scaled {target_service} target replicas to {replicas}."
        else:  # rollback
            revision = str(parameters.get("target_revision", "previous-healthy"))
            if client is not None:
                try:
                    await client.set(f"nexus:workload:{target_service}:revision", revision)
                    details["mode"] = "control-plane"
                except Exception:  # noqa: BLE001
                    pass
            details["target_revision"] = revision
            details["summary"] = f"Rolled back {target_service} to revision '{revision}'."

        self.history.append(details)
        return details


class IncidentMitigator(Protocol):
    """Protocol for notifying Incident Engine that an approved remediation mitigated an incident."""

    async def mark_mitigated(self, incident_id: str) -> None:
        """Mark incident mitigated."""


class HttpIncidentMitigator:
    """HTTP client updating incident status after approved remediation."""

    def __init__(self, incident_engine_url: str) -> None:
        self.base_url = incident_engine_url.rstrip("/")

    async def mark_mitigated(self, incident_id: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                await client.post(f"{self.base_url}/api/v1/incidents/{incident_id}/mitigate")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to notify incident engine of mitigation: %s", exc)


class AuditPublisher:
    """Optionally publishes remediation.executed.v1 events to Kafka."""

    def __init__(self, bootstrap_servers: str, enabled: bool) -> None:
        self.bootstrap_servers = bootstrap_servers
        self.enabled = enabled
        self._producer: AIOKafkaProducer | None = None

    async def start(self) -> None:
        if self.enabled and self._producer is None:
            self._producer = AIOKafkaProducer(
                bootstrap_servers=self.bootstrap_servers,
                value_serializer=lambda val: json.dumps(val, default=str).encode("utf-8"),
            )
            await self._producer.start()

    async def close(self) -> None:
        if self._producer is not None:
            await self._producer.stop()
            self._producer = None

    async def publish(self, audit: RemediationAuditRecord, parameters: dict[str, Any]) -> None:
        if not self.enabled or self._producer is None:
            return
        payload = {
            "event_id": str(uuid.uuid4()),
            "event_type": "remediation.executed.v1",
            "audit_id": audit.id,
            "incident_id": audit.incident_id,
            "proposal_id": audit.proposal_id,
            "action": audit.action,
            "target_service": audit.target_service,
            "approved_by": audit.actor_email,
            "outcome": audit.outcome,
            "parameters": parameters,
            "trace_id": audit.trace_id,
            "executed_at": audit.created_at.isoformat(),
        }
        try:
            await self._producer.send_and_wait("nexus.remediation.executed", payload)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to publish remediation.executed event: %s", exc)


class RemediationStore(Protocol):
    """Persistence contract for proposals and immutable audit logs."""

    async def list_proposals(self) -> list[RemediationProposalRecord]:
        """List remediation proposals newest first."""

    async def get_proposal(self, proposal_id: str) -> RemediationProposalRecord | None:
        """Fetch proposal by ID."""

    async def create_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        """Persist new pending proposal."""

    async def update_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        """Update proposal status/execution timestamps."""

    async def append_audit(self, entry: RemediationAuditRecord) -> RemediationAuditRecord:
        """Append immutable audit log record."""

    async def list_audits(self) -> list[RemediationAuditRecord]:
        """List immutable audit log records newest first."""


class InMemoryRemediationStore:
    """In-memory proposal and append-only audit store for unit tests."""

    def __init__(self) -> None:
        self._proposals: dict[str, RemediationProposalRecord] = {}
        self._audits: list[RemediationAuditRecord] = []

    async def list_proposals(self) -> list[RemediationProposalRecord]:
        return sorted(self._proposals.values(), key=lambda x: x.created_at, reverse=True)

    async def get_proposal(self, proposal_id: str) -> RemediationProposalRecord | None:
        return self._proposals.get(proposal_id)

    async def create_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        self._proposals[rec.id] = rec
        return rec

    async def update_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        self._proposals[rec.id] = rec
        return rec

    async def append_audit(self, entry: RemediationAuditRecord) -> RemediationAuditRecord:
        self._audits.append(entry)
        return entry

    async def list_audits(self) -> list[RemediationAuditRecord]:
        return sorted(self._audits, key=lambda x: x.created_at, reverse=True)


class PostgresRemediationStore:
    """Asyncpg Postgres store backed by remediation_proposals and remediation_audit_logs."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
        self._pool: asyncpg.Pool | None = None

    async def _pool_conn(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=5)
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _row_to_proposal(self, row: asyncpg.Record) -> RemediationProposalRecord:
        params = row["parameters_json"]
        if isinstance(params, str):
            params = json.loads(params)
        return RemediationProposalRecord(
            id=str(row["id"]),
            incident_id=str(row["incident_id"]),
            action=row["action"],
            target_service=row["target_service"],
            parameters=dict(params),
            status=row["status"],
            proposed_by=row["proposed_by"],
            approved_by_email=row["approved_by_email"],
            approved_at=row["approved_at"],
            executed_at=row["executed_at"],
            result_summary=row["result_summary"],
            created_at=row["created_at"],
        )

    def _row_to_audit(self, row: asyncpg.Record) -> RemediationAuditRecord:
        details = row["details_json"]
        if isinstance(details, str):
            details = json.loads(details)
        return RemediationAuditRecord(
            id=str(row["id"]),
            proposal_id=str(row["proposal_id"]),
            incident_id=str(row["incident_id"]),
            action=row["action"],
            target_service=row["target_service"],
            actor_email=row["actor_email"],
            outcome=row["outcome"],
            details=dict(details),
            trace_id=row["trace_id"],
            created_at=row["created_at"],
        )

    async def list_proposals(self) -> list[RemediationProposalRecord]:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM remediation_proposals ORDER BY created_at DESC LIMIT 100"
            )
        return [self._row_to_proposal(r) for r in rows]

    async def get_proposal(self, proposal_id: str) -> RemediationProposalRecord | None:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM remediation_proposals WHERE id = $1::uuid", proposal_id
            )
        return self._row_to_proposal(row) if row else None

    async def create_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO remediation_proposals (
                    id, incident_id, action, target_service, parameters_json,
                    status, proposed_by, approved_by_email, approved_at,
                    executed_at, result_summary, created_at
                )
                VALUES (
                    $1::uuid, $2::uuid, $3, $4, $5::jsonb, $6, $7, $8, $9, $10, $11, $12
                )
                """,
                rec.id,
                rec.incident_id,
                rec.action,
                rec.target_service,
                json.dumps(rec.parameters),
                rec.status,
                rec.proposed_by,
                rec.approved_by_email,
                rec.approved_at,
                rec.executed_at,
                rec.result_summary,
                rec.created_at,
            )
        return rec

    async def update_proposal(self, rec: RemediationProposalRecord) -> RemediationProposalRecord:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE remediation_proposals
                SET status = $2,
                    approved_by_email = $3,
                    approved_at = $4,
                    executed_at = $5,
                    result_summary = $6
                WHERE id = $1::uuid
                """,
                rec.id,
                rec.status,
                rec.approved_by_email,
                rec.approved_at,
                rec.executed_at,
                rec.result_summary,
            )
        return rec

    async def append_audit(self, entry: RemediationAuditRecord) -> RemediationAuditRecord:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO remediation_audit_logs (
                    id, proposal_id, incident_id, action, target_service,
                    actor_email, outcome, details_json, trace_id, created_at
                )
                VALUES ($1::uuid, $2::uuid, $3::uuid, $4, $5, $6, $7, $8::jsonb, $9, $10)
                """,
                entry.id,
                entry.proposal_id,
                entry.incident_id,
                entry.action,
                entry.target_service,
                entry.actor_email,
                entry.outcome,
                json.dumps(entry.details),
                entry.trace_id,
                entry.created_at,
            )
        return entry

    async def list_audits(self) -> list[RemediationAuditRecord]:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT * FROM remediation_audit_logs ORDER BY created_at DESC LIMIT 200"
            )
        return [self._row_to_audit(r) for r in rows]


def current_trace_id() -> str | None:
    """Return active OTel trace ID if valid."""
    span = trace.get_current_span()
    ctx = span.get_span_context() if span else None
    if ctx and ctx.is_valid:
        return format(ctx.trace_id, "032x")
    return None
