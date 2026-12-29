"""FastAPI application entrypoint for Nexus Core API."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.db import engine
from app.logging import configure_logging
from app.routers import health, me, orgs, pages, workspaces
from app.services.events import event_bus
from app.telemetry import setup_telemetry

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Startup and shutdown hooks."""
    logger.info("core-api starting up")
    await event_bus.start()
    yield
    await event_bus.stop()
    await engine.dispose()
    logger.info("core-api shut down")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure the FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    app = FastAPI(
        title="Nexus Core API",
        version="0.1.0",
        description="Multi-tenant organizations, workspaces, RBAC, and pages service.",
        lifespan=lifespan,
    )

    setup_telemetry(app, engine, cfg)

    app.include_router(health.router)
    app.include_router(me.router)
    app.include_router(orgs.router)
    app.include_router(workspaces.router)
    app.include_router(pages.router)

    return app


app = create_app()

