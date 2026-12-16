# ADR 0001: Monorepo Layout and Phase 1 Stack

- **Status:** Accepted
- **Date:** 2026-12-16
- **Phase:** 1 (Foundations)

## Context

Nexus combines a TypeScript/Next.js frontend, a Node.js/TypeScript API Gateway (and future Collab service), and Python/FastAPI backend services (`core-api`, and future `ai`, `indexer`, `anomaly`, `incident-engine`). We need a clean monorepo layout, package management strategy, local OIDC authentication mechanism, and OpenAPI-to-TypeScript client generation pipeline that keeps services independently deployable.

## Decision

1. **Monorepo Tooling**:
   - Use **npm workspaces** at the repository root for JavaScript/TypeScript packages (`apps/web`, `services/gateway`, `packages/api-types`, `packages/shared-config`) because Node.js 22 ships with npm natively without requiring additional global toolchain installs.
   - Keep each Python service (`services/core-api`, etc.) self-contained with its own `pyproject.toml`, `Dockerfile`, `tests/`, and `README.md`.
2. **API Gateway (`services/gateway`)**:
   - Implement in **Node.js + TypeScript (Fastify)** so it shares TypeScript types and packages (`packages/shared-config`) with `apps/web` and the future `services/collab` WebSocket service.
   - Responsibilities in Phase 1: JWT verification against the OIDC JWKS endpoint, forwarding verified identity claims (`X-Nexus-User-Id`, `X-Nexus-User-Email`, or signed internal context / bearer passthrough), Redis-backed rate limiting, and per-tenant quota checks.
3. **Core API (`services/core-api`)**:
   - Implement in **Python 3.13 + FastAPI + SQLAlchemy 2.0 (async) + Alembic + PostgreSQL + Redis**.
   - Expose `/openapi.json` so `packages/api-types` can generate typed TypeScript schemas and client helpers.
4. **Local & Dev OAuth2/OIDC Provider**:
   - Use **Dex** (or a container-based standard OIDC issuer) in `infra/docker/docker-compose.yml` for local development and E2E testing, issuing real RS256 ID/access tokens with a standard `/.well-known/openid-configuration` and `/keys` JWKS endpoint.
   - `services/gateway` and `services/core-api` validate tokens purely via OIDC/JWKS configuration from environment variables (no hardcoded dev secret bypasses in production code paths).
5. **Observability Baseline**:
   - Instrument `services/gateway` and `services/core-api` with OpenTelemetry SDKs and structured JSON logging from day one, exporting to an OTLP endpoint (configurable, defaulting to console/OTel Collector in Docker Compose).

## Consequences

- **Positive:** Zero extra package manager bootstrap friction on Windows/Linux CI; clean separation between JS and Python services; real OIDC/JWKS flow tested locally and in CI from Phase 1.
- **Negative / Trade-offs:** Root CI runs both npm workspace tasks and Python `pytest`/`ruff` tasks per service. Each service maintains its own Dockerfile and dependency lockfile.

