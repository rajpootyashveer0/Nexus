"""Shared pytest fixtures for Core API tests."""

from __future__ import annotations

import os
import time
from collections.abc import AsyncIterator, Callable

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import Settings, get_settings
from app.db import Base, get_db
from app.main import create_app
from app.services.auth import compute_gateway_signature

TEST_INTERNAL_SECRET = "pytest-ephemeral-gateway-hmac-secret"


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test settings."""
    return Settings(
        database_url=os.environ.get("TEST_DATABASE_URL", "sqlite+aiosqlite:///:memory:"),
        internal_auth_secret=TEST_INTERNAL_SECRET,
        otel_enabled=False,
    )


@pytest.fixture
async def db_session_factory(
    test_settings: Settings,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Create a clean schema per test and yield an async session factory."""
    engine = create_async_engine(test_settings.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    try:
        yield factory
    finally:
        await engine.dispose()


@pytest.fixture
async def client(
    test_settings: Settings,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncClient]:
    """Return an HTTPX AsyncClient wired to the FastAPI test app."""
    app = create_app(test_settings)

    async def override_get_db() -> AsyncIterator[AsyncSession]:
        async with db_session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    app.dependency_overrides[get_settings] = lambda: test_settings

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac


@pytest.fixture
def auth_headers() -> Callable[[str, str, str], dict[str, str]]:
    """Build valid HMAC-signed gateway identity headers for a test user."""

    def _build(subject: str, email: str, name: str) -> dict[str, str]:
        ts = str(int(time.time()))
        sig = compute_gateway_signature(TEST_INTERNAL_SECRET, subject, email, name, ts)
        return {
            "X-Nexus-User-Sub": subject,
            "X-Nexus-User-Email": email,
            "X-Nexus-User-Name": name,
            "X-Nexus-Timestamp": ts,
            "X-Nexus-Signature": sig,
        }

    return _build

