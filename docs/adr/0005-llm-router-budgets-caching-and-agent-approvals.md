# ADR 0005: Centralized LLM Router, Prompt Versioning, Caching, Per-Tenant Budgets, and Agent Edit Approvals

- **Status:** Accepted
- **Date:** 2026-12-30
- **Phase:** 4 (Agents and Cost Control)

## Context

Phase 4 adds an AI edit-proposal agent, a single LLM router supporting swappable models, response caching, prompt versioning, and hard per-tenant AI spend limits, plus asynchronous usage aggregation via Kafka.

## Decision

1. **Single Centralized LLM Router (`services/ai/app/router.py`)**:
   - All LLM calls (RAG chat, summarize, rewrite, and agent edit proposals) pass through `LLMRouter.complete(...)`.
   - The router resolves versioned prompt templates (`app/prompts.py`, e.g., `rag_chat@v1`, `agent_edit@v1`, `summarize@v1`, `rewrite@v1`), computes a deterministic cache key `(prompt_version, model, normalized_input)`, checks the cache (Redis with in-memory fallback), checks the organization's live AI budget, invokes the selected model tier (`fast` / `balanced` / `local-extractive-v1`), records latency & token usage, and emits `nexus.usage.logged` events to Kafka.

2. **Per-Tenant Budgets & Hard Overspend Stop**:
   - `tenant_quotas` stores `monthly_ai_budget_usd` (default `$25.00`).
   - Before invoking an uncached LLM completion, `LLMRouter` queries the tenant's current monthly spend (from Redis fast counter backed by Core API / Postgres `ai_usage_daily`) and rejects requests with `402 Payment Required` (`AI budget exceeded`) if `current_spend + estimated_cost > monthly_ai_budget_usd`.
   - Cache hits cost `$0.00`, return `cached: true`, and still emit `usage.logged` with `estimated_cost_usd: 0.0` so cost/cache-savings dashboards stay accurate.

3. **Human-in-the-Loop Agent Edit Proposals (`agent_edit_proposals`)**:
   - `POST /api/v1/ai/agent/propose` generates a proposed title/content edit and stores it as a `pending` record in `core-api` (`POST /api/v1/pages/{page_id}/proposals`).
   - The agent **never** writes directly to `pages`.
   - Only an authenticated `editor` or `owner` of that page can call `POST /api/v1/pages/{page_id}/proposals/{proposal_id}/approve` (which applies the edit to `pages`, emits `page.updated`, and marks the proposal `applied`) or `.../reject` (marks `rejected`).

4. **Asynchronous Usage Aggregator (`services/usage`)**:
   - Consumes `nexus.usage.logged` events from Redpanda/Kafka, aggregates daily spend, token counts, request latency, and cache hit counts per organization and model into `ai_usage_daily`, and updates Redis spend counters.

## Consequences

- **Positive:** Models can be swapped per task tier via environment config; cached responses cut cost to zero; budgets deterministically block overspend before LLM calls; agents cannot mutate documents without human approval.
- **Negative / Trade-offs:** Exact-match + normalized prompt caching trades semantic fuzziness for zero-dependency determinism and predictable cache invalidation across prompt versions.
