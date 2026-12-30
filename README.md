# Nexus

**AI-Native Collaborative Knowledge Workspace with a Self-Healing Platform**

Nexus is a multi-tenant collaborative knowledge workspace built phase by phase with production-grade engineering: real-time CRDT co-editing, permission-aware hybrid RAG, cost-controlled AI agents, OpenTelemetry observability, and an approval-gated self-healing remediation platform.

## Roadmap Status

- [x] **Phase 1 — Foundations**: Monorepo, CI, Docker Compose, OIDC auth (Dex), multi-tenant RBAC, PostgreSQL schema + Alembic migrations, API gateway, and TipTap rich-text editor.
- [x] **Phase 2 — Real-Time Collaboration**: Yjs WebSocket sync service (`services/collab`) with Redis pub/sub, live presence & cursors, threaded comments & `@mentions`, version history with restore, offline IndexedDB persistence & reconnect merge, and snapshot compaction.
- [x] **Phase 3 — Knowledge & AI**: Kafka event bus & Schema Registry (`redpanda`), versioned event schemas (`packages/schemas`), `services/indexer` chunking/embedding/ACL worker, `services/ai` hybrid RAG (pgvector + FTS/OpenSearch + RRF + reranking) with **in-query ACL filtering**, clickable citations, Markdown import/export, adversarial zero-leak suite, and CI golden-set eval gate.
- [x] **Phase 4 — Agents & Cost Control**: Approval-gated edit agents (`POST /api/v1/ai/agent/propose`, explicit human approve/reject in Core API & UI), centralized `LLMRouter`, versioned prompt registry, Redis response caching, per-tenant monthly AI budgets (`402` enforcement + `usage.logged` aggregator `services/usage`), and cost/latency/cache dashboards.
- [ ] **Phase 5 — Platform & Incidents** *(Next)*: Full OpenTelemetry telemetry pipeline, anomaly detection, runbook RAG incident engine, allowlisted remediator with audit log.
- [ ] **Phase 6 — Deploy & Harden**: Kubernetes/Helm/Terraform/ArgoCD canary releases, load/chaos/security testing, published benchmarks.

## Repository Structure

```text
nexus/
├── README.md
├── docs/
│   ├── architecture/        # System & phase architecture diagrams and specs
│   ├── adr/                 # Architecture Decision Records
│   ├── runbooks/            # Operational runbooks (Phase 5+)
│   ├── benchmarks/          # Load, search, cost, and recovery benchmarks (Phase 6)
│   └── threat-model.md      # Security threat model
├── apps/
│   └── web/                 # Next.js, TypeScript, TipTap, Yjs, TanStack Query, Tailwind
├── services/
│   ├── gateway/             # API Gateway: JWT validation, rate limits, collab tickets, AI routing
│   ├── collab/              # Real-time Yjs WebSocket server, Redis pub/sub, compaction
│   ├── core-api/            # FastAPI: orgs, workspaces, pages, versions, comments, RBAC, Kafka events
│   ├── indexer/             # Kafka consumer: parse, chunk, embed, attach ACL tags -> pgvector
│   ├── ai/                  # Hybrid search (in-query ACLs), RAG citations, LLM router, agents, evals
│   └── usage/               # Kafka usage.logged aggregator -> Postgres daily rollups & Redis budgets
├── packages/
│   ├── api-types/           # Generated TypeScript API types from OpenAPI
│   ├── schemas/             # Versioned Kafka event JSON Schemas & registry tool
│   └── shared-config/       # Shared lint/TS/config presets
├── infra/
│   └── docker/              # Local development Docker Compose and configs
├── tests/                   # Cross-service integration, e2e, and permission-leak suites
└── .github/workflows/       # CI pipelines
```

## Quickstart (Phase 1 Local Stack)

```bash
cp .env.example .env
cd infra/docker
docker-compose up --build
```

- Web App: `http://localhost:3000` (OIDC sign-in via Dex; dev accounts documented in [infra/docker/README.md](infra/docker/README.md))
- API Gateway: `http://localhost:8080/healthz`
- Collab WebSocket: `ws://localhost:8081/ws/{page_id}` (`http://localhost:8081/healthz`)
- Core API: `http://localhost:8000/docs`
- AI Service: `http://localhost:8001/docs`
- Indexer Health: `http://localhost:8002/healthz`
- Usage Health: `http://localhost:8003/healthz`
- Redpanda Schema Registry: `http://localhost:18081/subjects`

## Running Checks Locally

```bash
# Core API (Python)
services/core-api/.venv/Scripts/ruff check services/core-api/app services/core-api/tests services/core-api/migrations
services/core-api/.venv/Scripts/pytest services/core-api/tests -v

# Gateway & Web (Node.js workspaces)
npm run lint
npm run build
npm run test
```

## Documentation

- [System Architecture Overview](docs/architecture/overview.md)
- [ADR 0001: Monorepo Layout and Phase 1 Stack](docs/adr/0001-monorepo-and-phase1-stack.md)
- [ADR 0002: Multi-Tenancy, RBAC, and ACL Model](docs/adr/0002-tenancy-rbac-and-acl-model.md)
- [ADR 0003: Real-Time Yjs Collaboration and Compaction](docs/adr/0003-realtime-yjs-collab-and-compaction.md)
- [ADR 0004: Kafka Event Bus, Hybrid RAG, and In-Query ACL Filtering](docs/adr/0004-kafka-hybrid-rag-and-in-query-acl.md)
- [ADR 0005: LLM Router, Per-Tenant Budgets, Caching, and Agent Approvals](docs/adr/0005-llm-router-budgets-caching-and-agent-approvals.md)
- [Threat Model](docs/threat-model.md)

