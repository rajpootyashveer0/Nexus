# Nexus Telemetry Processor (`services/telemetry-processor`)

Consumes telemetry events (`nexus.telemetry.metrics`) via Kafka or HTTP ingestion, computes per-service rolling SLIs (`error_rate`, `p95_latency_ms`, `ai_spend_usd`, `error_budget_remaining`, `burn_rate`), exports Prometheus `/metrics`, and forwards windows to the Anomaly Detector (`services/anomaly`).

## Endpoints

- `GET /healthz`, `GET /readyz`, `GET /metrics`
- `GET /api/v1/telemetry/slis`
- `POST /api/v1/telemetry/ingest`
- `POST /api/v1/telemetry/inject-fault`
