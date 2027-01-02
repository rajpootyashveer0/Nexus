# Runbook: Error Rate Surge & Error-Budget Burn (`error_rate`)

- **Service Scope:** All HTTP/WebSocket services (`gateway`, `core-api`, `ai`, `collab`, `indexer`, `usage`)
- **Signal:** HTTP 5xx `error_rate` exceeds SLO (`> 5%`) or error-budget burn rate `> 2.0x`.
- **Recommended Allowlisted Action:** `rollback`

## Common Root Causes

1. **Bad Deployment or Schema Mismatch**: A recent container rollout introduced an unhandled exception, missing environment config, or breaking API contract.
2. **Upstream Dependency Failure**: Downstream dependency timeout or connection reset cascading into unhandled 500s.
3. **Auth / Signing Key Drift**: Misaligned `INTERNAL_AUTH_SECRET` or OIDC JWKS fetch errors failing verified requests.

## Verification Steps

1. Compare error rate timing against the most recent rollout timestamp or image revision.
2. Inspect structured JSON logs filtered by `level=ERROR` and correlate via `trace_id`.
3. Verify `/readyz` checks on upstream dependencies (`postgres`, `redis`, `core-api`).

## Safe Remediation

- Primary fix: **`rollback`** the degraded deployment to the last known healthy revision (e.g., `target_revision: previous-healthy`).
- If isolated to a non-critical experimental endpoint, use **`feature_flag_off`** to disable the failing path immediately while preserving editor uptime.
