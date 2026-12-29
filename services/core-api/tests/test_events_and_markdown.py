"""Tests for Phase 3 event emission, schema conformance, ACL tags, and Markdown I/O."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from httpx import AsyncClient

from app.services.events import event_bus

SCHEMA_DIR = (
    Path(__file__).resolve().parents[3] / "packages" / "schemas" / "events" / "v1"
)


async def test_kafka_events_acl_tags_and_markdown_roundtrip(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Page mutations emit schema-compliant events and ACL/Markdown endpoints enforce RBAC."""
    captured: list[tuple[str, dict[str, Any]]] = []

    async def record_event(topic: str, payload: dict[str, Any]) -> None:
        captured.append((topic, payload))

    event_bus.set_test_hook(record_event)
    try:
        owner_h = auth_headers("sub-ev-owner", "evowner@acme.test", "EV Owner")
        guest_h = auth_headers("sub-ev-guest", "evguest@acme.test", "EV Guest")

        owner_me = (await client.get("/api/v1/me", headers=owner_h)).json()
        guest_me = (await client.get("/api/v1/me", headers=guest_h)).json()

        org_id = (
            await client.post(
                "/api/v1/orgs", json={"name": "EventsOrg", "slug": "events-org"}, headers=owner_h
            )
        ).json()["id"]
        await client.post(
            f"/api/v1/orgs/{org_id}/members",
            json={"email": "evguest@acme.test", "role": "member"},
            headers=owner_h,
        )
        ws_id = (
            await client.post(
                f"/api/v1/orgs/{org_id}/workspaces",
                json={"name": "Knowledge", "slug": "knowledge"},
                headers=owner_h,
            )
        ).json()["id"]

        # Import Markdown page -> emits page.updated
        imp_res = await client.post(
            f"/api/v1/workspaces/{ws_id}/pages/import",
            json={"markdown": "# Incident Runbook\n\nRestart the worker pod.\nCheck logs."},
            headers=owner_h,
        )
        assert imp_res.status_code == 201
        page = imp_res.json()
        assert page["title"] == "Incident Runbook"
        assert "Restart the worker pod." in page["content_text"]

        # Export Markdown
        exp_res = await client.get(f"/api/v1/pages/{page['id']}/export", headers=owner_h)
        assert exp_res.status_code == 200
        assert exp_res.json()["markdown"].startswith("# Incident Runbook")

        # Share page -> emits page.shared
        share_res = await client.post(
            f"/api/v1/pages/{page['id']}/shares",
            json={"email": "evguest@acme.test", "role": "viewer"},
            headers=owner_h,
        )
        assert share_res.status_code == 201

        # Reindex trigger -> emits index.requested
        reidx = await client.post(f"/api/v1/pages/{page['id']}/reindex", headers=owner_h)
        assert reidx.status_code == 200
        assert reidx.json()["status"] == "queued"

        # Check /authz/acl-tags for owner (has ws + user) and guest (has user only)
        owner_acls = (await client.get("/api/v1/authz/acl-tags", headers=owner_h)).json()
        assert f"user:{owner_me['id']}" in owner_acls["acl_tags"]
        assert f"ws:{ws_id}" in owner_acls["acl_tags"]

        guest_acls = (await client.get("/api/v1/authz/acl-tags", headers=guest_h)).json()
        assert guest_acls["acl_tags"] == [f"user:{guest_me['id']}"]

        # Verify emitted events match v1 schema required fields
        topics = [t for t, _ in captured]
        assert topics == ["nexus.page.updated", "nexus.page.shared", "nexus.index.requested"]

        upd_schema = json.loads((SCHEMA_DIR / "page.updated.schema.json").read_text())
        for req in upd_schema["required"]:
            assert req in captured[0][1]

        shr_schema = json.loads((SCHEMA_DIR / "page.shared.schema.json").read_text())
        for req in shr_schema["required"]:
            assert req in captured[1][1]
        assert f"user:{guest_me['id']}" in captured[1][1]["acl_tags"]

        idx_schema = json.loads((SCHEMA_DIR / "index.requested.schema.json").read_text())
        for req in idx_schema["required"]:
            assert req in captured[2][1]
    finally:
        event_bus.set_test_hook(None)
