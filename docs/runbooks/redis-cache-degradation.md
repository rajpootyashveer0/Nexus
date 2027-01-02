# Runbook: Redis / Cache Degradation (`cache_flush`)

- **Service Scope:** `gateway`, `collab`, `ai`, `usage`
- **Signal:** Elevated Redis error rate, stale cache entries causing repeated 5xx deserialization errors, or corrupted cache keys.
- **Recommended Allowlisted Action:** `cache_flush`

## Common Root Causes

1. **Stale / Corrupted Prompt Cache Payload**: Schema change in cached JSON response causing repeated handler errors on cache hit.
2. **Redis Keyspace Eviction Pressure**: Cache memory pressure slowing hot lookup paths.

## Verification Steps

1. Verify Redis `ping` health and memory usage in Prometheus.
2. Check if errors occur specifically when `cached=true` entries are deserialized.

## Safe Remediation

- Primary fix: **`cache_flush`** on the impacted prefix (`nexus:ai:cache:*`) to clear corrupted cached entries safely while preserving persistent PostgreSQL data.
