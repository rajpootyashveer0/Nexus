# Nexus System Architecture

## 1. High-Level Target Architecture

Nexus is structured as a set of small, independently deployable services behind an API gateway, with Kafka decoupling asynchronous indexing, usage aggregation, and telemetry from user-facing request paths.

```mermaid
flowchart TB
    Web["Web App (Next.js, TypeScript, TipTap, Yjs)"]
    GW["API Gateway (JWT validation, rate limits, tenant quotas)"]

    Web -->|HTTPS / WSS| GW

    GW --> Collab["Collab Service (Phase 2: WebSocket, Yjs, Redis pub/sub, S3)"]
    GW --> Core["Core API (FastAPI, SQLAlchemy, Postgres, Redis)"]
    GW --> AI["AI Service (Phase 3+: Hybrid RAG, LLM Router, Agents)"]

    Core --> PG[("PostgreSQL")]
    Core --> Redis[("Redis")]

    Core -.->|Phase 3+| Kafka["Kafka Event Bus"]
    Kafka -.-> Indexer["Indexer Workers"]
    Kafka -.-> Usage["Usage / Cost Aggregator"]

    GW -.->|OTel| OTel["OpenTelemetry Collector"]
    Core -.->|OTel| OTel
    OTel -.->|Phase 5| Telemetry["Telemetry -> Anomaly -> Incident Engine -> Approval -> Remediator"]
```

## 2. Phase 1 (Foundations) Scope

Phase 1 delivers the vertical slice required to satisfy:
> **Done when:** a user can sign in, create a workspace, and edit a page with role checks enforced.

### Phase 1 Components

1. **Web App (`apps/web`)**:
   - Next.js (App Router, TypeScript, Tailwind CSS, TanStack Query).
   - OIDC sign-in flow and session management.
   - Organization & workspace switcher, page tree, and TipTap rich-text editor.
   - Read-only / disabled editing state for `viewer` roles; full edit capability for `editor` and `owner`.
2. **API Gateway (`services/gateway`)**:
   - Single ingress for browser/API traffic.
   - OIDC JWT validation via JWKS (with configurable issuer/audience).
   - Redis-backed per-user/per-tenant rate limiting and quota enforcement headers.
   - Structured JSON logging and OpenTelemetry tracing propagation (`traceparent`).
3. **Core API (`services/core-api`)**:
   - FastAPI + SQLAlchemy 2.x + Alembic migrations + PostgreSQL + Redis.
   - Multi-tenant domain model: `users`, `organizations`, `organization_memberships`, `workspaces`, `workspace_memberships`, `pages`, `page_shares`, `tenant_quotas`.
   - Strict RBAC (`owner`, `editor`, `viewer`) and explicit page-level sharing overrides.
   - OpenAPI spec generation used to build typed TypeScript clients in `packages/api-types`.
4. **Local OIDC Provider (Dev)**:
   - Lightweight OIDC server (`dex` or dev OIDC issuer in `infra/docker`) so local dev and integration tests exercise real OAuth2/OIDC + JWKS token validation without hard-coded bypass secrets.

## 3. Design Invariants

- **CRDT-first collaboration**: Page content schema stores both rich-text JSON/Markdown representation (Phase 1) and reserves CRDT state columns for Yjs binary snapshots (Phase 2).
- **ACL tags inside search**: Permissions are modeled explicitly on workspaces and pages from day one so Phase 3 indexers can attach ACL tags and filter inside search queries.
- **No hard-coded secrets**: All credentials, signing keys, and DSNs come from environment variables (or Vault in Phase 6).
- **Observability from day one**: Every service emits structured JSON logs with `trace_id`/`span_id` and OpenTelemetry spans/metrics.

