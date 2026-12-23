"""Integration tests for multi-tenancy, RBAC roles, quotas, and page editing."""

from __future__ import annotations

from collections.abc import Callable

from httpx import AsyncClient


async def test_workspace_creation_and_role_enforcement(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Owner, editor, and viewer roles behave accurately on workspace pages."""
    owner_h = auth_headers("sub-owner", "owner@acme.test", "Alice Owner")
    editor_h = auth_headers("sub-editor", "editor@acme.test", "Bob Editor")
    viewer_h = auth_headers("sub-viewer", "viewer@acme.test", "Carol Viewer")

    # Provision all users via /me
    for headers in (owner_h, editor_h, viewer_h):
        res = await client.get("/api/v1/me", headers=headers)
        assert res.status_code == 200

    # Create organization
    org_res = await client.post(
        "/api/v1/orgs",
        json={"name": "Acme Corp", "slug": "acme"},
        headers=owner_h,
    )
    assert org_res.status_code == 201
    org_id = org_res.json()["id"]

    # Add editor & viewer to org
    for email in ("editor@acme.test", "viewer@acme.test"):
        add_org = await client.post(
            f"/api/v1/orgs/{org_id}/members",
            json={"email": email, "role": "member"},
            headers=owner_h,
        )
        assert add_org.status_code == 201

    # Create workspace
    ws_res = await client.post(
        f"/api/v1/orgs/{org_id}/workspaces",
        json={"name": "Engineering", "slug": "eng", "description": "Eng docs"},
        headers=owner_h,
    )
    assert ws_res.status_code == 201
    ws_id = ws_res.json()["id"]
    assert ws_res.json()["role"] == "owner"

    # Assign editor and viewer roles on workspace
    res = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "editor@acme.test", "role": "editor"},
        headers=owner_h,
    )
    assert res.status_code == 201

    res = await client.post(
        f"/api/v1/workspaces/{ws_id}/members",
        json={"email": "viewer@acme.test", "role": "viewer"},
        headers=owner_h,
    )
    assert res.status_code == 201

    # Viewer cannot create a page
    viewer_create = await client.post(
        f"/api/v1/workspaces/{ws_id}/pages",
        json={"title": "Blocked"},
        headers=viewer_h,
    )
    assert viewer_create.status_code == 403

    # Editor can create and update a page
    create_page = await client.post(
        f"/api/v1/workspaces/{ws_id}/pages",
        json={
            "title": "Runbook 1",
            "content_json": {
                "type": "doc",
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": "v1"}]}],
            },
            "content_text": "v1",
        },
        headers=editor_h,
    )
    assert create_page.status_code == 201
    page = create_page.json()
    page_id = page["id"]
    assert page["version"] == 1
    assert f"ws:{ws_id}" in page["acl_tags"]

    # Viewer can read the page
    read_page = await client.get(f"/api/v1/pages/{page_id}", headers=viewer_h)
    assert read_page.status_code == 200
    assert read_page.json()["effective_role"] == "viewer"

    # Viewer cannot update the page
    viewer_edit = await client.patch(
        f"/api/v1/pages/{page_id}",
        json={"title": "Hacked"},
        headers=viewer_h,
    )
    assert viewer_edit.status_code == 403

    # Editor updates page with optimistic version check
    editor_edit = await client.patch(
        f"/api/v1/pages/{page_id}",
        json={"title": "Runbook 1 Updated", "content_text": "v2", "expected_version": 1},
        headers=editor_h,
    )
    assert editor_edit.status_code == 200
    assert editor_edit.json()["version"] == 2
    assert editor_edit.json()["title"] == "Runbook 1 Updated"

    # Stale expected_version returns 409 Conflict
    stale_edit = await client.patch(
        f"/api/v1/pages/{page_id}",
        json={"title": "Stale", "expected_version": 1},
        headers=editor_h,
    )
    assert stale_edit.status_code == 409


async def test_explicit_page_share_and_tenant_quotas(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Explicit page shares grant access and tenant quotas block excess creation."""
    owner_h = auth_headers("sub-q-owner", "qowner@acme.test", "Q Owner")
    guest_h = auth_headers("sub-q-guest", "guest@acme.test", "Guest")

    await client.get("/api/v1/me", headers=owner_h)
    await client.get("/api/v1/me", headers=guest_h)

    org_id = (
        await client.post(
            "/api/v1/orgs", json={"name": "QuotaOrg", "slug": "quota"}, headers=owner_h
        )
    ).json()["id"]

    # Add guest to org (not to workspace)
    await client.post(
        f"/api/v1/orgs/{org_id}/members",
        json={"email": "guest@acme.test", "role": "member"},
        headers=owner_h,
    )

    # Set max_workspaces=1, max_pages=1
    q_res = await client.patch(
        f"/api/v1/orgs/{org_id}/quota",
        json={"max_workspaces": 1, "max_pages": 1},
        headers=owner_h,
    )
    assert q_res.status_code == 200

    ws_id = (
        await client.post(
            f"/api/v1/orgs/{org_id}/workspaces",
            json={"name": "WS1", "slug": "ws1"},
            headers=owner_h,
        )
    ).json()["id"]

    # Second workspace blocked by quota
    ws2_res = await client.post(
        f"/api/v1/orgs/{org_id}/workspaces",
        json={"name": "WS2", "slug": "ws2"},
        headers=owner_h,
    )
    assert ws2_res.status_code == 403

    page_id = (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/pages",
            json={"title": "Shared Page"},
            headers=owner_h,
        )
    ).json()["id"]

    # Second page blocked by quota
    page2_res = await client.post(
        f"/api/v1/workspaces/{ws_id}/pages",
        json={"title": "Page 2"},
        headers=owner_h,
    )
    assert page2_res.status_code == 403

    # Guest cannot read before share
    assert (await client.get(f"/api/v1/pages/{page_id}", headers=guest_h)).status_code == 403

    # Share page with guest as editor
    share_res = await client.post(
        f"/api/v1/pages/{page_id}/shares",
        json={"email": "guest@acme.test", "role": "editor"},
        headers=owner_h,
    )
    assert share_res.status_code == 201

    guest_read = await client.get(f"/api/v1/pages/{page_id}", headers=guest_h)
    assert guest_read.status_code == 200
    assert guest_read.json()["effective_role"] == "editor"

    guest_edit = await client.patch(
        f"/api/v1/pages/{page_id}",
        json={"title": "Guest Edited"},
        headers=guest_h,
    )
    assert guest_edit.status_code == 200
