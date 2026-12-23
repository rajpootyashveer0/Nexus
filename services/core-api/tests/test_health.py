"""Health and OpenAPI contract tests."""

from __future__ import annotations

from httpx import AsyncClient


async def test_healthz_and_openapi(client: AsyncClient) -> None:
    """Service responds healthy and publishes OpenAPI schema."""
    res = await client.get("/healthz")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}

    openapi = await client.get("/openapi.json")
    assert openapi.status_code == 200
    paths = openapi.json()["paths"]
    assert "/api/v1/me" in paths
    assert "/api/v1/orgs" in paths
    assert "/api/v1/pages/{page_id}" in paths

