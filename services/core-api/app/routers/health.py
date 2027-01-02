"""Liveness, readiness, and Prometheus metrics endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


@router.get("/readyz")
async def readyz(db: AsyncSession = Depends(get_db)) -> dict[str, str]:
    """Readiness probe verifying PostgreSQL connectivity."""
    try:
        await db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database unavailable",
        ) from exc
    return {"status": "ready"}


@router.get("/metrics")
async def metrics() -> Response:
    """Minimal Prometheus text exposition endpoint for service health."""
    body = (
        "# HELP nexus_service_up Whether nexus-core-api is serving traffic.\n"
        "# TYPE nexus_service_up gauge\n"
        'nexus_service_up{service="nexus-core-api"} 1\n'
    )
    return Response(content=body, media_type="text/plain; version=0.0.4")

