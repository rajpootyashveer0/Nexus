"""End-to-end Phase 5 verification across all 4 live FastAPI services over HTTP:
injected fault -> grouped incident -> suggested Runbook RAG cause -> approved fix -> audit log.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import os
import socket
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _signed_headers(secret: str, subject: str, email: str, name: str = "OnCall") -> dict[str, str]:
    ts = str(int(time.time()))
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


async def _wait_healthy(client: httpx.AsyncClient, url: str) -> None:
    for _ in range(50):
        try:
            res = await client.get(f"{url}/healthz")
            if res.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.2)
    raise TimeoutError(f"Service did not become healthy at {url}")


@pytest.fixture
def phase5_stack() -> Iterator[dict[str, str]]:
    """Launch all 4 live Phase 5 FastAPI services on ephemeral localhost ports."""
    secret = "e2e-phase5-secret"
    rem_url = f"http://127.0.0.1:{_free_port()}"
    inc_url = f"http://127.0.0.1:{_free_port()}"
    anom_url = f"http://127.0.0.1:{_free_port()}"
    tel_url = f"http://127.0.0.1:{_free_port()}"

    base_env = os.environ.copy()
    base_env.update(
        {
            "OTEL_ENABLED": "false",
            "KAFKA_ENABLED": "false",
            "DATABASE_URL": "",
            "REDIS_URL": "",
            "INTERNAL_AUTH_SECRET": secret,
        }
    )

    specs = [
        ("remediator", int(rem_url.rsplit(":", 1)[1]), {"INCIDENT_ENGINE_URL": inc_url}),
        (
            "incident-engine",
            int(inc_url.rsplit(":", 1)[1]),
            {"REMEDIATOR_URL": rem_url, "RUNBOOKS_DIR": str(ROOT / "docs" / "runbooks")},
        ),
        ("anomaly", int(anom_url.rsplit(":", 1)[1]), {"INCIDENT_ENGINE_URL": inc_url}),
        ("telemetry-processor", int(tel_url.rsplit(":", 1)[1]), {"ANOMALY_SERVICE_URL": anom_url}),
    ]

    procs: list[subprocess.Popen[bytes]] = []
    try:
        for svc_dir, port, extra_env in specs:
            svc_path = ROOT / "services" / svc_dir
            py = svc_path / ".venv" / "Scripts" / "python.exe"
            if not py.exists():
                py = svc_path / ".venv" / "bin" / "python"
            env = base_env.copy()
            env.update(extra_env)
            proc = subprocess.Popen(
                [
                    str(py),
                    "-m",
                    "uvicorn",
                    "app.main:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=str(svc_path),
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            procs.append(proc)

        yield {
            "secret": secret,
            "rem_url": rem_url,
            "inc_url": inc_url,
            "anom_url": anom_url,
            "tel_url": tel_url,
        }
    finally:
        for proc in procs:
            proc.terminate()
        for proc in procs:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


@pytest.mark.asyncio
async def test_injected_fault_produces_grouped_incident_cause_and_approved_fix(
    phase5_stack: dict[str, str],
) -> None:
    """Verify full Phase 5 flow: fault injection -> grouped incident -> cause -> approved fix."""
    rem_url = phase5_stack["rem_url"]
    inc_url = phase5_stack["inc_url"]
    anom_url = phase5_stack["anom_url"]
    tel_url = phase5_stack["tel_url"]
    secret = phase5_stack["secret"]

    async with httpx.AsyncClient(timeout=10.0) as client:
        for url in (rem_url, inc_url, anom_url, tel_url):
            await _wait_healthy(client, url)

        # 1. Inject two error bursts -> must group into ONE incident with Runbook RAG cause
        r1 = await client.post(
            f"{tel_url}/api/v1/telemetry/inject-fault",
            json={"service": "core-api", "fault_type": "error_burst", "count": 10},
        )
        r2 = await client.post(
            f"{tel_url}/api/v1/telemetry/inject-fault",
            json={"service": "core-api", "fault_type": "error_burst", "count": 10},
        )
        assert r1.status_code == 200 and r2.status_code == 200

        incidents = (await client.get(f"{inc_url}/api/v1/incidents")).json()
        assert len(incidents) == 1
        inc = incidents[0]
        assert inc["anomaly_count"] == 2
        assert inc["suggested_action"] == "rollback"
        assert "error-budget-burn.md" in inc["runbook_citations"][0]["source"]
        assert inc["status"] == "open"

        # 2. Verify pending remediation exists and has NOT executed or written audit logs yet
        props = (await client.get(f"{rem_url}/api/v1/remediations")).json()
        assert len(props) == 1
        assert props[0]["status"] == "pending"
        assert (await client.get(f"{rem_url}/api/v1/remediations/audit")).json() == []

        # 3. Approve fix with signed operator headers -> executes, mitigates incident & logs audit
        approved = await client.post(
            f"{rem_url}/api/v1/remediations/{props[0]['id']}/approve",
            headers=_signed_headers(secret, "op-1", "oncall@acme.test"),
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "executed"

        updated_inc = (await client.get(f"{inc_url}/api/v1/incidents/{inc['id']}")).json()
        assert updated_inc["status"] == "mitigated"

        audits = (await client.get(f"{rem_url}/api/v1/remediations/audit")).json()
        assert len(audits) == 1
        assert audits[0]["action"] == "rollback"
        assert audits[0]["actor_email"] == "oncall@acme.test"
        assert audits[0]["outcome"] == "executed"
