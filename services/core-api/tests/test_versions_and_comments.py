"""Tests for Phase 2 Yjs snapshots, version history/restore, comments, and RBAC."""

from __future__ import annotations

import base64
from collections.abc import Callable

from httpx import AsyncClient


async def _setup_workspace(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str], str, str]:
    owner_h = auth_headers("sub-p2-owner", "owner@collab.test", "Owner")
    editor_h = auth_headers("sub-p2-editor", "editor@collab.test", "Editor")
    viewer_h = auth_headers("sub-p2-viewer", "viewer@collab.test", "Viewer")
    outsider_h = auth_headers("sub-p2-outsider", "outsider@other.test", "Outsider")

    for hdr in (owner_h, editor_h, viewer_h, outsider_h):
        assert (await client.get("/api/v1/me", headers=hdr)).status_code == 200

    org_id = (
        await client.post(
            "/api/v1/orgs", json={"name": "Collab Org", "slug": "collab-org"}, headers=owner_h
        )
    ).json()["id"]

    for email in ("editor@collab.test", "viewer@collab.test"):
        res = await client.post(
            f"/api/v1/orgs/{org_id}/members",
            json={"email": email, "role": "member"},
            headers=owner_h,
        )
        assert res.status_code == 201

    ws_id = (
        await client.post(
            f"/api/v1/orgs/{org_id}/workspaces",
            json={"name": "Docs", "slug": "docs"},
            headers=owner_h,
        )
    ).json()["id"]

    assert (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            json={"email": "editor@collab.test", "role": "editor"},
            headers=owner_h,
        )
    ).status_code == 201
    assert (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/members",
            json={"email": "viewer@collab.test", "role": "viewer"},
            headers=owner_h,
        )
    ).status_code == 201

    page_id = (
        await client.post(
            f"/api/v1/workspaces/{ws_id}/pages",
            json={"title": "Design Spec", "content_text": "initial text"},
            headers=owner_h,
        )
    ).json()["id"]

    return owner_h, editor_h, viewer_h, outsider_h, ws_id, page_id


async def test_snapshots_version_history_and_restore(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Compacted Yjs snapshots, version checkpoints, and restores enforce RBAC and epochs."""
    owner_h, editor_h, viewer_h, outsider_h, _ws_id, page_id = await _setup_workspace(
        client, auth_headers
    )

    # Initial version recorded at page creation
    versions_res = await client.get(f"/api/v1/pages/{page_id}/versions", headers=viewer_h)
    assert versions_res.status_code == 200
    versions = versions_res.json()
    assert len(versions) == 1
    assert versions[0]["version_number"] == 1
    assert versions[0]["snapshot_reason"] == "initial"
    v1_id = versions[0]["id"]

    # Save compacted Yjs snapshot as editor
    yjs_v2 = base64.b64encode(b"yjs-binary-state-v2").decode("ascii")
    snap_res = await client.put(
        f"/api/v1/pages/{page_id}/snapshot",
        json={
            "yjs_state_b64": yjs_v2,
            "content_text": "edited via yjs",
            "snapshot_reason": "compaction",
            "expected_doc_epoch": 1,
        },
        headers=editor_h,
    )
    assert snap_res.status_code == 200
    assert snap_res.json()["yjs_state_b64"] == yjs_v2
    assert snap_res.json()["doc_epoch"] == 1

    # Viewer and outsider cannot push snapshots or restore versions
    assert (
        await client.put(
            f"/api/v1/pages/{page_id}/snapshot",
            json={"yjs_state_b64": yjs_v2},
            headers=viewer_h,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"/api/v1/pages/{page_id}/versions/{v1_id}/restore", headers=viewer_h
        )
    ).status_code == 403
    assert (
        await client.get(f"/api/v1/pages/{page_id}/versions", headers=outsider_h)
    ).status_code == 403

    # Manual checkpoint
    ckpt = await client.post(
        f"/api/v1/pages/{page_id}/versions",
        json={"snapshot_reason": "manual"},
        headers=owner_h,
    )
    assert ckpt.status_code == 201
    assert ckpt.json()["version_number"] == 3
    assert ckpt.json()["has_yjs_state"] is True

    # Restore v1 -> increments doc_epoch to 2 and restores content_text
    restore_res = await client.post(
        f"/api/v1/pages/{page_id}/versions/{v1_id}/restore",
        headers=editor_h,
    )
    assert restore_res.status_code == 200
    assert restore_res.json()["doc_epoch"] == 2
    assert restore_res.json()["content_text"] == "initial text"

    # Stale epoch snapshot is rejected with 409 Conflict
    stale_snap = await client.put(
        f"/api/v1/pages/{page_id}/snapshot",
        json={"yjs_state_b64": yjs_v2, "expected_doc_epoch": 1},
        headers=editor_h,
    )
    assert stale_snap.status_code == 409


async def test_comments_mentions_and_rbac_isolation(
    client: AsyncClient,
    auth_headers: Callable[[str, str, str], dict[str, str]],
) -> None:
    """Comments support threads, @mentions, resolution, and strict RBAC/tenant checks."""
    owner_h, editor_h, viewer_h, outsider_h, _ws_id, page_id = await _setup_workspace(
        client, auth_headers
    )

    # Viewer cannot create comment
    assert (
        await client.post(
            f"/api/v1/pages/{page_id}/comments",
            json={"body": "Viewer blocked"},
            headers=viewer_h,
        )
    ).status_code == 403

    # Editor creates comment with @mention and selection anchor
    c_res = await client.post(
        f"/api/v1/pages/{page_id}/comments",
        json={
            "body": "Please review this section @owner@collab.test",
            "anchor_json": {"from": 10, "to": 24},
        },
        headers=editor_h,
    )
    assert c_res.status_code == 201
    comment = c_res.json()
    comment_id = comment["id"]
    assert comment["mentions"] == ["owner@collab.test"]

    # Owner replies in thread
    reply_res = await client.post(
        f"/api/v1/pages/{page_id}/comments",
        json={"body": "Looks good!", "parent_comment_id": comment_id},
        headers=owner_h,
    )
    assert reply_res.status_code == 201
    assert reply_res.json()["parent_comment_id"] == comment_id

    # Viewer can read comments, outsider cannot
    assert (
        await client.get(f"/api/v1/pages/{page_id}/comments", headers=viewer_h)
    ).status_code == 200
    assert (
        await client.get(f"/api/v1/pages/{page_id}/comments", headers=outsider_h)
    ).status_code == 403

    # Editor cannot edit/delete owner's reply, but owner can delete editor's comment
    assert (
        await client.patch(
            f"/api/v1/pages/{page_id}/comments/{reply_res.json()['id']}",
            json={"body": "Tampered"},
            headers=editor_h,
        )
    ).status_code == 403

    resolve_res = await client.patch(
        f"/api/v1/pages/{page_id}/comments/{comment_id}",
        json={"is_resolved": True},
        headers=editor_h,
    )
    assert resolve_res.status_code == 200
    assert resolve_res.json()["is_resolved"] is True

    del_res = await client.delete(
        f"/api/v1/pages/{page_id}/comments/{comment_id}",
        headers=owner_h,
    )
    assert del_res.status_code == 204
