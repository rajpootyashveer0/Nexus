# Nexus System Architecture

## 1. High-Level Target Architecture

Nexus is structured as a set of small, independently deployable services behind an API gateway, with Kafka decoupling asynchronous indexing, usage aggregation, and telemetry from user-facing request paths.

```mermaid
flowchart TB
    Web["Web App (Next.js, TypeScript, TipTap, Yjs)"]
    GW["API Gateway (JWT validation, rate limits, tenant quotas)"]

    Web -->|HTTPS / WSS| GW

    GW --> Collab["Collab Service (WebSocket, Yjs, Redis pub/sub, Snapshots)"]
    GW --> Core["Core API (FastAPI, SQLAlchemy, Postgres, Redis)"]
    GW --> AI["AI Service (Hybrid RAG, Reranker, Citations, Evals)"]

    Collab --> Redis[("Redis")]
    Collab --> Core
    Core --> PG[("PostgreSQL + pgvector")]
    Core --> Redis
    AI --> PG
    AI -.->|Optional| OS[("OpenSearch")]

    Core -->|page.updated / page.shared / index.requested| Kafka["Kafka Event Bus + Schema Registry"]
    AI -->|usage.logged| Kafka
    Kafka --> Indexer["Indexer Worker (Parse, Chunk, Embed, ACL Tags)"]
    Indexer --> PG
    Kafka --> Usage["Usage / Cost Aggregator (Budgets & Metrics)"]
    Usage --> PG
    Usage --> Redis

    GW -.->|OTel| OTel["OpenTelemetry Collector"]
    Core -.->|OTel| OTel
    AI -.->|OTel| OTel
    Collab -.->|OTel| OTel
    OTel -->|Prometheus Metrics| Prom[("Prometheus + SLO Alerts")]
    OTel -->|telemetry| TP["Telemetry Processor"]
    TP --> Anomaly["Anomaly Detector"]
    Anomaly -->|anomaly.detected| Incident["Incident Engine (Runbook RAG)"]
    Incident -->|pending proposal| Remediator["Remediator (Allowlist + Audit Log)"]
    Web -->|Approve / Reject| GW
    GW --> Incident
    GW --> Remediator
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

## 3. Phase 2 (Real-Time Collaboration) Scope

Phase 2 satisfies:
> **Done when:** many simultaneous editors stay consistent, and offline edits merge correctly.

### Phase 2 Additions

1. **Collab Service (`services/collab`)**:
   - WebSocket Yjs sync (`y-protocols/sync` & `awareness`) with Redis pub/sub multi-instance fanout.
   - Ticket/JWT authentication and live RBAC check against `core-api` (dropping Yjs updates from `viewer` sockets).
   - Periodic and on-disconnect snapshot compaction (`Y.encodeStateAsUpdate`) persisted to `core-api`.
2. **Core API Extensions (`services/core-api`)**:
   - Binary `yjs_state` + `doc_epoch` on `pages` and immutable `page_versions` history with restore.
   - Threaded `page_comments` with anchor metadata, `@mentions`, and resolve/reopen actions.
3. **Web App (`apps/web`)**:
   - TipTap `Collaboration` + `CollaborationCursor` bound to Yjs (`y-websocket` + `y-indexeddb` offline storage).
   - Live presence avatars, connection/offline indicator, Comments panel, and Version History drawer with restore.

## 4. Phase 3 (Knowledge and AI) Scope

Phase 3 satisfies:
> **Done when:** the adversarial permission-leak suite shows zero leaks and evals run on every pull request.

### Phase 3 Additions

1. **Event Bus & Schemas (`packages/schemas`, Redpanda Kafka + Schema Registry)**:
   - Versioned event contracts (`page.updated.v1`, `page.shared.v1`, `index.requested.v1`, `usage.logged.v1`).
2. **Indexer Worker (`services/indexer`)**:
   - Consumes Kafka page events, chunks content with heading metadata, embeds chunks, attaches `acl_tags`, and upserts to `document_chunks` (`pgvector` + FTS).
3. **AI Service (`services/ai`)**:
   - Hybrid search (vector + keyword + RRF + reranker) with **in-query ACL filtering**, RAG chat with clickable citations, summarize/rewrite endpoints, and a golden-set CI evaluation harness (`recall@k`, citation precision, zero-leak checks).
4. **Content & UI Enhancements (`services/core-api`, `apps/web`)**:
   - Markdown import/export and in-app Search & AI Assistant panel.

## 5. Phase 4 (Agents and Cost Control) Scope

Phase 4 satisfies:
> **Done when:** agent edits apply only after approval, and budgets stop overspend.

### Phase 4 Additions

1. **Centralized LLM Router (`services/ai`)**:
   - Versioned prompt registry, model routing (`local` / OpenAI-compatible tiers), Redis/in-memory response caching, and pre-call per-tenant budget enforcement.
2. **Approval-Gated Edit Agent (`services/ai` + `services/core-api`)**:
   - Agent proposes structured edits into `agent_edit_proposals` (`pending`); pages update only when an `editor`/`owner` approves the proposal.
3. **Usage & Cost Aggregator (`services/usage`)**:
   - Consumes `nexus.usage.logged` events from Kafka and aggregates daily cost, tokens, latency, and cache hit rate into `ai_usage_daily` + Redis spend counters.
4. **Web UI (`apps/web`)**:
   - Agent "Propose Edit" flow with diff preview + Approve/Reject actions, plus Cost, Latency & Cache Savings dashboard.

## 6. Phase 5 (Platform and Incidents) Scope

Phase 5 satisfies:
> **Done when:** an injected fault produces a grouped incident, a suggested cause, and an approved fix.

### Phase 5 Additions

1. **OpenTelemetry & Observability Stack (`infra/observability/`)**:
   - Unified OTLP trace collection (`otel-collector`) across all services, Prometheus metric scraping + SLO error-budget alert rules (`slo-alerts.yml`), and Kafka telemetry pipelines.
2. **Telemetry Processor (`services/telemetry-processor`) & Anomaly Detector (`services/anomaly`)**:
   - Rolling SLI aggregation (`error_rate`, `p95_latency_ms`, `ai_spend_usd`, `error_budget_burn_rate`), `/metrics` export, and hybrid Z-score + SLO threshold detection generating deterministic `fingerprint` events.
3. **Incident Engine (`services/incident-engine`)**:
   - Deduplicates/groups repeated anomalies into one active incident by `fingerprint` and uses hybrid RAG over `docs/runbooks/*.md` + past incidents to generate `probable_cause`, citations, and a `pending` remediation proposal.
4. **Safe Allowlisted Remediator (`services/remediator`)**:
   - Enforces the fixed allowlist (`rollback`, `scale`, `cache_flush`, `feature_flag_off`), blocks execution until explicit human approval, applies the fix, and appends to the immutable audit log.
5. **Ops & Incidents UI (`apps/web`)**:
   - Live SLO dashboard, one-click fault injection demo, grouped incidents with runbook citations, and Approve/Reject remediation controls.

## 7. Design Invariants

- **CRDT-first collaboration**: Page content schema stores both rich-text JSON/Markdown representation (Phase 1) and reserves CRDT state columns for Yjs binary snapshots (Phase 2).
- **ACL tags inside search**: Permissions are modeled explicitly on workspaces and pages from day one so Phase 3 indexers can attach ACL tags and filter inside search queries.
- **No hard-coded secrets**: All credentials, signing keys, and DSNs come from environment variables (or Vault in Phase 6).
- **Observability from day one**: Every service emits structured JSON logs with `trace_id`/`span_id` and OpenTelemetry spans/metrics.

