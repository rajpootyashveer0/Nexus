# Nexus Anomaly Detector (`services/anomaly`)

Evaluates rolling service SLI snapshots (`error_rate`, `p95_latency_ms`, `ai_spend_usd`) using rolling Z-scores plus SLO guardrails, emits deduplicatable `anomaly.detected` events with deterministic fingerprints, and forwards them to `services/incident-engine`.

## Endpoints

- `GET /healthz`, `GET /readyz`
- `POST /api/v1/anomaly/evaluate`
- `GET /api/v1/anomaly/baselines`
