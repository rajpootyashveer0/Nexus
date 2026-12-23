# Nexus Core API

Multi-tenant domain service managing users, organizations, tenant quotas, workspaces, role-based access control (`owner`, `editor`, `viewer`), pages, and page-level sharing.

## Local Development

```bash
python -m venv .venv
source .venv/bin/activate  # or .venv\Scripts\Activate.ps1 on Windows
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload --port 8000
```

## Testing & Linting

```bash
ruff check app tests migrations
pytest
```

Set `TEST_DATABASE_URL` to run tests against PostgreSQL instead of the default in-memory `aiosqlite` test database.

## Environment Variables

See repository `.env.example` for `DATABASE_URL`, `REDIS_URL`, `OIDC_ISSUER_URL`, `OIDC_JWKS_URL`, `OIDC_AUDIENCE`, `INTERNAL_AUTH_SECRET`, and `OTEL_EXPORTER_OTLP_ENDPOINT`.

