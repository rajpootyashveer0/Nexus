# Nexus Observability Stack

Local and Kubernetes-ready observability configuration for Phase 5:

- `otel-collector-config.yaml`: Receives OTLP gRPC (`4317`) and HTTP (`4318`) traces/metrics/logs from all Nexus services and exports Prometheus metrics on `:8889`.
- `prometheus.yml`: Scrapes `otel-collector`, `telemetry-processor`, `core-api`, `ai`, and `gateway`, and evaluates `slo-alerts.yml`.
- `slo-alerts.yml`: Defines SLO error-budget burn (`error_rate > 5%`), `p95_latency_ms > 800ms`, and AI spend alert rules.
