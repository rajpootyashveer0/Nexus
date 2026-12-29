# ADR 0004: Kafka Event Bus, Versioned Schemas, Hybrid RAG, and In-Query ACL Filtering

- **Status:** Accepted
- **Date:** 2026-12-29
- **Phase:** 3 (Knowledge and AI)

## Context

Phase 3 introduces asynchronous document indexing, hybrid search (keyword + vector) with reranking, RAG chat with citations, and automated CI quality gates. Two core design rules govern this phase:
1. Kafka must decouple indexing, usage tracking, and telemetry from user requests.
2. Every chunk must store ACL tags, and the ACL filter must run **inside** the search query, never after it.

## Decision

1. **Kafka + Schema Registry (`redpanda` in local Docker Compose)**:
   - Use **Redpanda** (`docker.redpanda.com/redpandadata/redpanda`) as the Kafka-compatible broker with an integrated Schema Registry so local development runs Kafka and Schema Registry in a single container without ZooKeeper.
   - Versioned JSON/Avro-compatible event schemas live in `packages/schemas/events/v1/` (`page.updated`, `page.shared`, `index.requested`, `usage.logged`).

2. **Hybrid Storage & Search Engine (`pgvector` + PostgreSQL FTS + optional OpenSearch)**:
   - Upgrade the PostgreSQL Docker image to `pgvector/pgvector:pg16` so `document_chunks` stores both a `vector(384)` embedding column (indexed with HNSW/IVFFlat) and a `tsvector` full-text search column (indexed with GIN), plus `acl_tags TEXT[]` (indexed with GIN).
   - `services/ai` runs **in-query ACL filtering** directly inside SQL (`WHERE acl_tags && :caller_tags`) and in optional OpenSearch DSL (`bool.filter.terms.acl_tags`) so unauthorized chunks are never scored, ranked, or returned to the reranker or LLM.
   - Combine vector similarity and keyword BM25/TS rank via **Reciprocal Rank Fusion (RRF)**, followed by a deterministic reranker.

3. **Pluggable Embeddings & LLM Generation (Offline-Safe CI + Production API)**:
   - Default to a deterministic local dense projector (`local-hash-384`) and extractive citation synthesizer when no external LLM API key is configured, and support OpenAI-compatible HTTP endpoints via `EMBEDDING_PROVIDER` / `LLM_PROVIDER` environment variables.
   - This ensures CI evals and adversarial permission-leak suites run deterministically on every pull request with zero external API keys or network dependencies.

4. **Dedicated Indexer (`services/indexer`) and AI Service (`services/ai`)**:
   - `services/core-api` publishes `page.updated`, `page.shared`, and `index.requested` events asynchronously to Kafka without blocking HTTP responses.
   - `services/indexer` consumes those events, validates against `packages/schemas`, chunks Markdown/text with section metadata, generates embeddings, and upserts chunks + `acl_tags` (`ws:{workspace_id}`, `user:{shared_user_id}`).
   - `services/ai` exposes `/api/v1/ai/search`, `/api/v1/ai/chat`, `/api/v1/ai/summarize`, `/api/v1/ai/rewrite`, and `/evals` harness.

## Consequences

- **Positive:** Zero-leak in-query ACL enforcement in both SQL and OpenSearch paths; full Kafka decoupling; deterministic CI eval quality gate on every PR.
- **Negative / Trade-offs:** Local `local-hash-384` embeddings prioritize deterministic keyword/subword matching in CI; production deployments should configure a neural embedding model via environment variables for full semantic recall.
