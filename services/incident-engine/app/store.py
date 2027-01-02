"""Incident storage (in-memory & Postgres), grouping, and Remediator client."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

import asyncpg
import httpx
from pydantic import BaseModel, Field

from app.runbook_rag import RunbookRagEngine

logger = logging.getLogger(__name__)


class AnomalyInput(BaseModel):
    """Anomaly detected event ingested by the Incident Engine."""

    event_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    fingerprint: str = Field(min_length=1, max_length=180)
    service: str = Field(min_length=1, max_length=80)
    metric_name: str = Field(min_length=1, max_length=80)
    observed_value: float
    baseline_value: float = 0.0
    z_score: float = 3.0
    severity: Literal["low", "medium", "high", "critical"] = "high"
    symptom_summary: str = Field(min_length=1)
    trace_id: str | None = None
    detected_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class IncidentRecord(BaseModel):
    """Grouped operational incident with runbook root-cause citations."""

    id: str
    fingerprint: str
    service: str
    severity: str
    status: str
    title: str
    summary: str
    probable_cause: str
    suggested_action: str
    runbook_citations: list[dict[str, Any]]
    similar_incident_ids: list[str] = Field(default_factory=list)
    anomaly_count: int
    proposal_id: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime
    resolved_at: datetime | None = None
    created_at: datetime


class RemediatorClient(Protocol):
    """Protocol for filing pending remediation proposals."""

    async def propose(
        self,
        *,
        incident_id: str,
        action: str,
        target_service: str,
        parameters: dict[str, Any],
        reason: str,
    ) -> dict[str, Any] | None:
        """Create a pending remediation proposal without executing it."""


class HttpRemediatorClient:
    """HTTP client posting pending remediation proposals to services/remediator."""

    def __init__(self, remediator_url: str, internal_secret: str | None = None) -> None:
        self.base_url = remediator_url.rstrip("/")
        self.internal_secret = internal_secret

    def _service_headers(self) -> dict[str, str]:
        subject = "service:incident-engine"
        email = "incident-engine@nexus.internal"
        display_name = "Nexus Incident Engine"
        ts = str(int(time.time()))
        headers = {
            "X-Nexus-Subject": subject,
            "X-Nexus-Email": email,
            "X-Nexus-Name": display_name,
            "X-Nexus-Timestamp": ts,
        }
        if self.internal_secret:
            msg = f"{subject}\n{email}\n{display_name}\n{ts}".encode()
            headers["X-Nexus-Signature"] = hmac.new(
                self.internal_secret.encode("utf-8"),
                msg,
                hashlib.sha256,
            ).hexdigest()
        return headers

    async def propose(
        self,
        *,
        incident_id: str,
        action: str,
        target_service: str,
        parameters: dict[str, Any],
        reason: str,
    ) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                res = await client.post(
                    f"{self.base_url}/api/v1/remediations",
                    json={
                        "incident_id": incident_id,
                        "action": action,
                        "target_service": target_service,
                        "parameters": parameters,
                        "proposed_by": "incident-engine",
                        "result_summary": reason,
                    },
                    headers=self._service_headers(),
                )
            if res.status_code >= 400:
                logger.warning("Remediator rejected proposal: %s", res.text)
                return None
            return dict(res.json())
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to reach remediator service: %s", exc)
            return None


class IncidentStore(Protocol):
    """Incident persistence contract."""

    async def list_incidents(self) -> list[IncidentRecord]:
        """List incidents newest first."""

    async def get_incident(self, incident_id: str) -> IncidentRecord | None:
        """Fetch incident by ID."""

    async def find_open_by_fingerprint(self, fingerprint: str) -> IncidentRecord | None:
        """Find existing open incident with matching fingerprint."""

    async def create_incident(self, record: IncidentRecord) -> IncidentRecord:
        """Persist a new incident."""

    async def increment_grouped(
        self, incident_id: str, *, severity: str, summary: str, seen_at: datetime
    ) -> IncidentRecord:
        """Group another anomaly into an open incident."""

    async def attach_proposal(self, incident_id: str, proposal_id: str) -> IncidentRecord | None:
        """Attach pending remediation proposal ID."""

    async def update_status(
        self, incident_id: str, status: str
    ) -> IncidentRecord | None:
        """Mark incident mitigated or resolved."""


class InMemoryIncidentStore:
    """Thread-safe / single-process in-memory incident store for tests and standalone mode."""

    def __init__(self) -> None:
        self._items: dict[str, IncidentRecord] = {}

    async def list_incidents(self) -> list[IncidentRecord]:
        return sorted(self._items.values(), key=lambda x: x.last_seen_at, reverse=True)

    async def get_incident(self, incident_id: str) -> IncidentRecord | None:
        return self._items.get(incident_id)

    async def find_open_by_fingerprint(self, fingerprint: str) -> IncidentRecord | None:
        for inc in self._items.values():
            if inc.fingerprint == fingerprint and inc.status == "open":
                return inc
        return None

    async def create_incident(self, record: IncidentRecord) -> IncidentRecord:
        self._items[record.id] = record
        return record

    async def increment_grouped(
        self, incident_id: str, *, severity: str, summary: str, seen_at: datetime
    ) -> IncidentRecord:
        inc = self._items[incident_id]
        rank = {"low": 1, "medium": 2, "high": 3, "critical": 4}
        next_sev = severity if rank.get(severity, 0) > rank.get(inc.severity, 0) else inc.severity
        updated = inc.model_copy(
            update={
                "anomaly_count": inc.anomaly_count + 1,
                "severity": next_sev,
                "summary": summary,
                "last_seen_at": seen_at,
            }
        )
        self._items[incident_id] = updated
        return updated

    async def attach_proposal(self, incident_id: str, proposal_id: str) -> IncidentRecord | None:
        inc = self._items.get(incident_id)
        if not inc:
            return None
        updated = inc.model_copy(update={"proposal_id": proposal_id})
        self._items[incident_id] = updated
        return updated

    async def update_status(self, incident_id: str, status: str) -> IncidentRecord | None:
        inc = self._items.get(incident_id)
        if not inc:
            return None
        now = datetime.now(UTC) if status == "resolved" else inc.resolved_at
        updated = inc.model_copy(update={"status": status, "resolved_at": now})
        self._items[incident_id] = updated
        return updated


class PostgresIncidentStore:
    """Asyncpg Postgres store backed by Core API's incidents table."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url.replace("postgresql+asyncpg://", "postgresql://")
        self._pool: asyncpg.Pool | None = None
        self._proposal_map: dict[str, str] = {}

    async def _pool_conn(self) -> asyncpg.Pool:
        if self._pool is None:
            self._pool = await asyncpg.create_pool(self.database_url, min_size=1, max_size=5)
        return self._pool

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    def _row_to_record(self, row: asyncpg.Record) -> IncidentRecord:
        citations_raw = row["runbook_citations"]
        if isinstance(citations_raw, str):
            citations = json.loads(citations_raw)
        else:
            citations = list(citations_raw)
        inc_id = str(row["id"])
        return IncidentRecord(
            id=inc_id,
            fingerprint=row["fingerprint"],
            service=row["service"],
            severity=row["severity"],
            status=row["status"],
            title=row["title"],
            summary=row["summary"],
            probable_cause=row["probable_cause"],
            suggested_action=row["suggested_action"],
            runbook_citations=citations,
            anomaly_count=int(row["anomaly_count"]),
            proposal_id=self._proposal_map.get(inc_id) or (
                str(row["proposal_id"]) if "proposal_id" in row and row["proposal_id"] else None
            ),
            first_seen_at=row["first_seen_at"],
            last_seen_at=row["last_seen_at"],
            resolved_at=row["resolved_at"],
            created_at=row["created_at"],
        )

    async def list_incidents(self) -> list[IncidentRecord]:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                """
                SELECT i.*,
                       (SELECT rp.id FROM remediation_proposals rp
                        WHERE rp.incident_id = i.id
                        ORDER BY rp.created_at DESC LIMIT 1) AS proposal_id
                FROM incidents i
                ORDER BY i.last_seen_at DESC
                LIMIT 100
                """
            )
        return [self._row_to_record(r) for r in rows]

    async def get_incident(self, incident_id: str) -> IncidentRecord | None:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT i.*,
                       (SELECT rp.id FROM remediation_proposals rp
                        WHERE rp.incident_id = i.id
                        ORDER BY rp.created_at DESC LIMIT 1) AS proposal_id
                FROM incidents i
                WHERE i.id = $1::uuid
                """,
                incident_id,
            )
        return self._row_to_record(row) if row else None

    async def find_open_by_fingerprint(self, fingerprint: str) -> IncidentRecord | None:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                SELECT * FROM incidents
                WHERE fingerprint = $1 AND status = 'open'
                ORDER BY last_seen_at DESC
                LIMIT 1
                """,
                fingerprint,
            )
        return self._row_to_record(row) if row else None

    async def create_incident(self, record: IncidentRecord) -> IncidentRecord:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO incidents (
                    id, fingerprint, service, severity, status, title, summary,
                    probable_cause, suggested_action, runbook_citations, anomaly_count,
                    first_seen_at, last_seen_at, resolved_at, created_at
                )
                VALUES (
                    $1::uuid, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb, $11, $12, $13, $14, $15
                )
                """,
                record.id,
                record.fingerprint,
                record.service,
                record.severity,
                record.status,
                record.title,
                record.summary,
                record.probable_cause,
                record.suggested_action,
                json.dumps(record.runbook_citations),
                record.anomaly_count,
                record.first_seen_at,
                record.last_seen_at,
                record.resolved_at,
                record.created_at,
            )
        return record

    async def increment_grouped(
        self, incident_id: str, *, severity: str, summary: str, seen_at: datetime
    ) -> IncidentRecord:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE incidents
                SET anomaly_count = anomaly_count + 1,
                    severity = $2,
                    summary = $3,
                    last_seen_at = $4
                WHERE id = $1::uuid
                RETURNING *
                """,
                incident_id,
                severity,
                summary,
                seen_at,
            )
        return self._row_to_record(row)

    async def attach_proposal(self, incident_id: str, proposal_id: str) -> IncidentRecord | None:
        self._proposal_map[incident_id] = proposal_id
        return await self.get_incident(incident_id)

    async def update_status(self, incident_id: str, status: str) -> IncidentRecord | None:
        pool = await self._pool_conn()
        async with pool.acquire() as conn:
            row = await conn.fetchrow(
                """
                UPDATE incidents
                SET status = $2,
                    resolved_at = CASE WHEN $2 = 'resolved' THEN NOW() ELSE resolved_at END
                WHERE id = $1::uuid
                RETURNING *
                """,
                incident_id,
                status,
            )
        return self._row_to_record(row) if row else None


async def process_anomaly(
    event: AnomalyInput,
    *,
    store: IncidentStore,
    rag: RunbookRagEngine,
    remediator: RemediatorClient,
) -> tuple[IncidentRecord, bool]:
    """Group anomaly into an existing open incident or open a diagnosed incident + proposal."""
    existing = await store.find_open_by_fingerprint(event.fingerprint)
    if existing is not None:
        updated = await store.increment_grouped(
            existing.id,
            severity=event.severity,
            summary=event.symptom_summary,
            seen_at=event.detected_at,
        )
        return updated, False

    past = [inc.model_dump() for inc in await store.list_incidents()]
    diagnosis = rag.diagnose(
        service=event.service,
        metric_name=event.metric_name,
        symptom_summary=event.symptom_summary,
        past_incidents=past,
    )
    now = datetime.now(UTC)
    inc = IncidentRecord(
        id=str(uuid.uuid4()),
        fingerprint=event.fingerprint,
        service=event.service,
        severity=event.severity,
        status="open",
        title=f"[{event.service}] {event.metric_name} anomaly",
        summary=event.symptom_summary,
        probable_cause=diagnosis["probable_cause"],
        suggested_action=diagnosis["suggested_action"],
        runbook_citations=diagnosis["runbook_citations"],
        similar_incident_ids=diagnosis["similar_incident_ids"],
        anomaly_count=1,
        first_seen_at=event.detected_at,
        last_seen_at=event.detected_at,
        created_at=now,
    )
    await store.create_incident(inc)

    proposal = await remediator.propose(
        incident_id=inc.id,
        action=diagnosis["suggested_action"],
        target_service=event.service,
        parameters=diagnosis["suggested_parameters"],
        reason=f"Auto-suggested from runbook RAG: {diagnosis['probable_cause']}",
    )
    if proposal and proposal.get("id"):
        attached = await store.attach_proposal(inc.id, str(proposal["id"]))
        if attached:
            inc = attached

    return inc, True
