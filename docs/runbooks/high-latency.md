# Runbook: High Request Latency Spike (`p95_latency_ms`)

- **Service Scope:** `gateway`, `core-api`, `ai`, `collab`
- **Signal:** `p95_latency_ms` exceeds SLO (`> 800 ms`) or rolling Z-score `>= 2.5`.
- **Recommended Allowlisted Action:** `scale` (or `cache_flush` if stale hot-key contention)

## Common Root Causes

1. **Downstream Saturation / Connection Pool Exhaustion**: Slow PostgreSQL vector/FTS queries or high concurrent AI traffic saturating worker pools.
2. **Cold Cache / Uncached LLM Storm**: Sudden surge of unique uncached RAG queries hitting upstream model endpoints synchronously.
3. **Hot Document CRDT Broadcast Lag**: High concurrent edits on a single `collab` room causing event-loop pressure.

## Verification Steps

1. Inspect `trace_id` samples in OpenTelemetry / `telemetry-processor` SLI breakdown for the affected route.
2. Check PostgreSQL active queries and Redis latency metrics in Prometheus (`nexus_request_duration_ms`).
3. Confirm whether cache hit rate dropped sharply alongside the latency jump.

## Safe Remediation

- First choice: **`scale`** target service replicas (e.g., `replicas: 3`) to absorb traffic spike cleanly without losing active connections.
- Alternative if cache-miss storm confirmed: **`cache_flush`** or **`feature_flag_off`** on heavy optional enrichment (`reranker_enabled`).
