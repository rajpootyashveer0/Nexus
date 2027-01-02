"""FastAPI application for Nexus Safe Remediator."""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, status
from pydantic import BaseModel, Field

from app.config import Settings, get_settings
from app.executor import (
    ALLOWLISTED_ACTIONS,
    AuditPublisher,
    ExecutionDriver,
    HttpIncidentMitigator,
    IncidentMitigator,
    InMemoryRemediationStore,
    PostgresRemediationStore,
    RemediationAuditRecord,
    RemediationProposalRecord,
    RemediationStore,
    SafeRemediationDriver,
    current_trace_id,
)
from app.logging import configure_logging
from app.telemetry import setup_telemetry


class CreateRemediationRequest(BaseModel):
    """Create a pending remediation proposal (never executed until approved)."""

    incident_id: str
    action: str = Field(min_length=1, max_length=40)
    target_service: str = Field(min_length=1, max_length=80)
    parameters: dict[str, Any] = Field(default_factory=dict)
    proposed_by: str = "incident-engine"
    result_summary: str = ""


class OperatorIdentity(BaseModel):
    """Verified operator identity performing proposal or approval."""

    subject: str
    email: str


def _verify_operator(
    settings: Settings,
    x_nexus_subject: str | None = Header(default=None),
    x_nexus_email: str | None = Header(default=None),
    x_nexus_name: str | None = Header(default="Operator"),
    x_nexus_timestamp: str | None = Header(default=None),
    x_nexus_signature: str | None = Header(default=None),
) -> OperatorIdentity:
    """Verify gateway-signed identity headers when INTERNAL_AUTH_SECRET is configured."""
    if settings.internal_auth_secret:
        if not (x_nexus_subject and x_nexus_email and x_nexus_timestamp and x_nexus_signature):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Missing signed gateway identity headers",
            )
        try:
            ts = int(x_nexus_timestamp)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid gateway timestamp",
            ) from exc
        if abs(int(time.time()) - ts) > 300:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Expired gateway signature",
            )
        expected = hmac.new(
            settings.internal_auth_secret.encode("utf-8"),
            f"{x_nexus_subject}\n{x_nexus_email}\n{x_nexus_name or ''}\n{ts}".encode(),
            hashlib.sha256,
        ).hexdigest()
        if not hmac.compare_digest(expected, x_nexus_signature):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid gateway signature",
            )
        return OperatorIdentity(subject=x_nexus_subject, email=x_nexus_email)

    return OperatorIdentity(
        subject=x_nexus_subject or "dev-operator",
        email=x_nexus_email or "operator@nexus.local",
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create configured Remediator FastAPI app."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    store: RemediationStore = (
        PostgresRemediationStore(cfg.database_url)
        if cfg.database_url
        else InMemoryRemediationStore()
    )
    driver: ExecutionDriver = SafeRemediationDriver(cfg.redis_url)
    mitigator: IncidentMitigator = HttpIncidentMitigator(cfg.incident_engine_url)
    publisher = AuditPublisher(cfg.kafka_bootstrap_servers, cfg.kafka_enabled)

    def get_store() -> RemediationStore:
        return app.state.remediation_store  # type: ignore[no-any-return]

    def get_driver() -> ExecutionDriver:
        return app.state.execution_driver  # type: ignore[no-any-return]

    def get_mitigator() -> IncidentMitigator:
        return app.state.incident_mitigator  # type: ignore[no-any-return]

    def get_publisher() -> AuditPublisher:
        return app.state.audit_publisher  # type: ignore[no-any-return]

    def get_operator(
        x_nexus_subject: str | None = Header(default=None),
        x_nexus_email: str | None = Header(default=None),
        x_nexus_name: str | None = Header(default="Operator"),
        x_nexus_timestamp: str | None = Header(default=None),
        x_nexus_signature: str | None = Header(default=None),
    ) -> OperatorIdentity:
        return _verify_operator(
            cfg,
            x_nexus_subject=x_nexus_subject,
            x_nexus_email=x_nexus_email,
            x_nexus_name=x_nexus_name,
            x_nexus_timestamp=x_nexus_timestamp,
            x_nexus_signature=x_nexus_signature,
        )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        application.state.remediation_store = store
        application.state.execution_driver = driver
        application.state.incident_mitigator = mitigator
        application.state.audit_publisher = publisher
        await publisher.start()
        yield
        await publisher.close()
        if isinstance(application.state.remediation_store, PostgresRemediationStore):
            await application.state.remediation_store.close()

    app = FastAPI(
        title="Nexus Safe Remediator",
        version="0.1.0",
        description="Fixed allowlist remediation proposals with human approval gate & audit log.",
        lifespan=lifespan,
    )
    app.state.remediation_store = store
    app.state.execution_driver = driver
    app.state.incident_mitigator = mitigator
    app.state.audit_publisher = publisher
    setup_telemetry(app, cfg)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/api/v1/remediations", response_model=list[RemediationProposalRecord])
    async def list_proposals(
        s: RemediationStore = Depends(get_store),
    ) -> list[RemediationProposalRecord]:
        return await s.list_proposals()

    @app.get("/api/v1/remediations/audit", response_model=list[RemediationAuditRecord])
    async def list_audits(
        s: RemediationStore = Depends(get_store),
    ) -> list[RemediationAuditRecord]:
        return await s.list_audits()

    @app.post(
        "/api/v1/remediations",
        response_model=RemediationProposalRecord,
        status_code=status.HTTP_201_CREATED,
    )
    async def create_proposal(
        payload: CreateRemediationRequest,
        _operator: OperatorIdentity = Depends(get_operator),
        s: RemediationStore = Depends(get_store),
    ) -> RemediationProposalRecord:
        if payload.action not in ALLOWLISTED_ACTIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Action '{payload.action}' is not in allowlist: "
                    f"{sorted(ALLOWLISTED_ACTIONS)}"
                ),
            )
        rec = RemediationProposalRecord(
            id=str(uuid.uuid4()),
            incident_id=payload.incident_id,
            action=payload.action,
            target_service=payload.target_service,
            parameters=payload.parameters,
            status="pending",
            proposed_by=payload.proposed_by,
            result_summary=payload.result_summary,
            created_at=datetime.now(UTC),
        )
        return await s.create_proposal(rec)

    @app.post(
        "/api/v1/remediations/{proposal_id}/approve",
        response_model=RemediationProposalRecord,
    )
    async def approve_proposal(
        proposal_id: str,
        operator: OperatorIdentity = Depends(get_operator),
        s: RemediationStore = Depends(get_store),
        drv: ExecutionDriver = Depends(get_driver),
        mit: IncidentMitigator = Depends(get_mitigator),
        pub: AuditPublisher = Depends(get_publisher),
    ) -> RemediationProposalRecord:
        prop = await s.get_proposal(proposal_id)
        if not prop:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        if prop.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Proposal already processed with status '{prop.status}'",
            )
        if prop.action not in ALLOWLISTED_ACTIONS:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Action is outside remediation allowlist",
            )

        now = datetime.now(UTC)
        details = await drv.execute(
            action=prop.action,
            target_service=prop.target_service,
            parameters=prop.parameters,
        )
        updated = prop.model_copy(
            update={
                "status": "executed",
                "approved_by_email": operator.email,
                "approved_at": now,
                "executed_at": now,
                "result_summary": str(details.get("summary", "Executed")),
            }
        )
        await s.update_proposal(updated)
        await mit.mark_mitigated(prop.incident_id)

        audit = RemediationAuditRecord(
            id=str(uuid.uuid4()),
            proposal_id=prop.id,
            incident_id=prop.incident_id,
            action=prop.action,
            target_service=prop.target_service,
            actor_email=operator.email,
            outcome="executed",
            details=details,
            trace_id=current_trace_id(),
            created_at=now,
        )
        await s.append_audit(audit)
        await pub.publish(audit, prop.parameters)
        return updated

    @app.post(
        "/api/v1/remediations/{proposal_id}/reject",
        response_model=RemediationProposalRecord,
    )
    async def reject_proposal(
        proposal_id: str,
        operator: OperatorIdentity = Depends(get_operator),
        s: RemediationStore = Depends(get_store),
        pub: AuditPublisher = Depends(get_publisher),
    ) -> RemediationProposalRecord:
        prop = await s.get_proposal(proposal_id)
        if not prop:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        if prop.status != "pending":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Proposal already processed with status '{prop.status}'",
            )
        now = datetime.now(UTC)
        updated = prop.model_copy(
            update={
                "status": "rejected",
                "approved_by_email": operator.email,
                "approved_at": now,
                "result_summary": f"Rejected by {operator.email}",
            }
        )
        await s.update_proposal(updated)
        audit = RemediationAuditRecord(
            id=str(uuid.uuid4()),
            proposal_id=prop.id,
            incident_id=prop.incident_id,
            action=prop.action,
            target_service=prop.target_service,
            actor_email=operator.email,
            outcome="rejected",
            details={"reason": "operator_rejected"},
            trace_id=current_trace_id(),
            created_at=now,
        )
        await s.append_audit(audit)
        await pub.publish(audit, prop.parameters)
        return updated

    return app


app = create_app()
