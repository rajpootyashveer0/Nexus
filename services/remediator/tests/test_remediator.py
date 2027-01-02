"""Tests for Remediator allowlist enforcement, approval gate, auth checks, and audit log."""

from __future__ import annotations

import hashlib
import hmac
import time
import uuid
from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient

from app.config import Settings
from app.executor import SafeRemediationDriver
from app.main import create_app


def _signed_headers(secret: str, subject: str, email: str) -> dict[str, str]:
    ts = str(int(time.time()))
    name = "Site Reliability Engineer"
    sig = hmac.new(
        secret.encode("utf-8"),
        f"{subject}\n{email}\n{name}\n{ts}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return {
        "X-Nexus-Subject": subject,
        "X-Nexus-Email": email,
        "X-Nexus-Name": name,
        "X-Nexus-Timestamp": ts,
        "X-Nexus-Signature": sig,
    }


@pytest.fixture
async def remediator_client() -> AsyncIterator[
    tuple[AsyncClient, list[str], SafeRemediationDriver]
]:
    """Create Remediator client with captured mitigation notifications & signed-header check."""
    settings = Settings(
        otel_enabled=False,
        kafka_enabled=False,
        database_url="",
        redis_url="",
        internal_auth_secret="test-remediator-secret",
    )
    app = create_app(settings)

    mitigated: list[str] = []

    class StubMitigator:
        async def mark_mitigated(self, incident_id: str) -> None:
            mitigated.append(incident_id)

    driver = SafeRemediationDriver()
    app.state.execution_driver = driver
    app.state.incident_mitigator = StubMitigator()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, mitigated, driver


async def test_remediator_enforces_allowlist_signature_approval_and_audit(
    remediator_client: tuple[AsyncClient, list[str], SafeRemediationDriver],
) -> None:
    """Only allowlisted actions & signed approvals execute, leaving an immutable audit log."""
    client, mitigated, driver = remediator_client
    secret = "test-remediator-secret"
    headers = _signed_headers(secret, "sre-1", "sre@acme.test")
    inc_id = str(uuid.uuid4())

    # 1. Spoofed / missing signature must be rejected
    unauth = await client.post(
        "/api/v1/remediations",
        json={"incident_id": inc_id, "action": "scale", "target_service": "ai"},
        headers={"X-Nexus-Subject": "evil", "X-Nexus-Email": "evil@attacker.test"},
    )
    assert unauth.status_code == 401

    # 2. Disallowed action must be rejected
    bad_action = await client.post(
        "/api/v1/remediations",
        json={"incident_id": inc_id, "action": "drop_database", "target_service": "postgres"},
        headers=headers,
    )
    assert bad_action.status_code == 400

    # 3. Allowlisted action stays pending and does not execute yet
    created = await client.post(
        "/api/v1/remediations",
        json={
            "incident_id": inc_id,
            "action": "scale",
            "target_service": "ai",
            "parameters": {"replicas": 3},
        },
        headers=headers,
    )
    assert created.status_code == 201
    prop = created.json()
    assert prop["status"] == "pending"
    assert len(driver.history) == 0

    # 4. Human approval executes action, marks incident mitigated, and writes audit log
    approved = await client.post(f"/api/v1/remediations/{prop['id']}/approve", headers=headers)
    assert approved.status_code == 200
    assert approved.json()["status"] == "executed"
    assert approved.json()["approved_by_email"] == "sre@acme.test"
    assert len(driver.history) == 1
    assert mitigated == [inc_id]

    audits = await client.get("/api/v1/remediations/audit")
    assert audits.status_code == 200
    audit_list = audits.json()
    assert len(audit_list) == 1
    assert audit_list[0]["actor_email"] == "sre@acme.test"
    assert audit_list[0]["outcome"] == "executed"
    assert audit_list[0]["action"] == "scale"
