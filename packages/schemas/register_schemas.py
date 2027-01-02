"""Register versioned JSON schemas with Kafka Schema Registry (Redpanda/Confluent compatible)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import httpx

SCHEMA_DIR = Path(__file__).parent / "events" / "v1"
TOPICS = {
    "page.updated.schema.json": "nexus.page.updated-value",
    "page.shared.schema.json": "nexus.page.shared-value",
    "index.requested.schema.json": "nexus.index.requested-value",
    "usage.logged.schema.json": "nexus.usage.logged-value",
    "telemetry.metric.schema.json": "nexus.telemetry.metrics-value",
    "anomaly.detected.schema.json": "nexus.anomaly.detected-value",
    "remediation.executed.schema.json": "nexus.remediation.executed-value",
}


def register_all(registry_url: str) -> dict[str, int]:
    """Register all v1 schemas and return mapping of subject -> schema ID."""
    results: dict[str, int] = {}
    base = registry_url.rstrip("/")
    with httpx.Client(timeout=10.0) as client:
        for filename, subject in TOPICS.items():
            raw_schema = (SCHEMA_DIR / filename).read_text(encoding="utf-8")
            resp = client.post(
                f"{base}/subjects/{subject}/versions",
                json={"schemaType": "JSON", "schema": raw_schema},
                headers={"Content-Type": "application/vnd.schemaregistry.v1+json"},
            )
            resp.raise_for_status()
            results[subject] = int(resp.json()["id"])
    return results


if __name__ == "__main__":
    url = os.environ.get("SCHEMA_REGISTRY_URL", "http://localhost:18081")
    ids = register_all(url)
    print(json.dumps(ids, indent=2))
