"""Adversarial permission-leak and auth spoofing tests (must show zero leaks)."""

from __future__ import annotations

from collections.abc import Callable

from httpx import AsyncClient


async def test_cross_tenant_isolation_zero_leaks(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Users in Tenant A cannot read, list, edit, or share resources in Tenant B."""
    tenant_a_h = auth_headers("sub-a", "alice@alpha.test", "Alice Alpha")
    tenant_b_h = auth_headers("sub-b", "bob@beta.test", "Bob Beta")

    await client.get("/api/v1/me", headers=tenant_a_h)
    await client.get("/api/v1/me", headers=tenant_b_h)

    org_a = (
        await client.post(
            "/api/v1/orgs", json={"name": "Alpha", "slug": "alpha"}, headers=tenant_a_h
        )
    ).json()["id"]
    ws_a = (
        await client.post(
            f"/api/v1/orgs/{org_a}/workspaces",
            json={"name": "Secret Alpha", "slug": "secret-alpha"},
            headers=tenant_a_h,
        )
    ).json()["id"]
    page_a = (
        await client.post(
            f"/api/v1/workspaces/{ws_a}/pages",
            json={"title": "Alpha Confidential", "content_text": "top-secret-alpha"},
            headers=tenant_a_h,
        )
    ).json()["id"]

    # Tenant B attempts across Tenant A boundaries
    res = await client.get(f"/api/v1/orgs/{org_a}/workspaces", headers=tenant_b_h)
    assert res.status_code == 403
    res = await client.get(f"/api/v1/orgs/{org_a}/quota", headers=tenant_b_h)
    assert res.status_code == 403
    res = await client.get(f"/api/v1/workspaces/{ws_a}/pages", headers=tenant_b_h)
    assert res.status_code == 403
    res = await client.get(f"/api/v1/pages/{page_a}", headers=tenant_b_h)
    assert res.status_code == 403
    assert (
        await client.patch(
            f"/api/v1/pages/{page_a}", json={"title": "Leak"}, headers=tenant_b_h
        )
    ).status_code == 403

    # Tenant A cannot share page across tenant boundary to Tenant B user
    cross_share = await client.post(
        f"/api/v1/pages/{page_a}/shares",
        json={"email": "bob@beta.test", "role": "viewer"},
        headers=tenant_a_h,
    )
    assert cross_share.status_code == 400


async def test_unauthenticated_and_spoofed_headers_rejected(client: AsyncClient) -> None:
    """Requests without valid auth or with forged gateway signatures return 401."""
    assert (await client.get("/api/v1/me")).status_code == 401

    forged = {
        "X-Nexus-User-Sub": "sub-admin",
        "X-Nexus-User-Email": "admin@acme.test",
        "X-Nexus-User-Name": "Spoofer",
        "X-Nexus-Timestamp": "1700000000",
        "X-Nexus-Signature": "deadbeef",
    }
    assert (await client.get("/api/v1/me", headers=forged)).status_code == 401
