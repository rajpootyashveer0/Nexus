# ADR 0006: Telemetry Pipeline, Anomaly Detection, Runbook RAG, and Allowlisted Remediator

- **Status:** Accepted
- **Date:** 2027-01-02
- **Phase:** 5 — Platform and Incidents

## Context

Phase 5 requires end-to-end observability and self-healing capabilities across Nexus services:
> **Done when:** an injected fault produces a grouped incident, a suggested cause, and an approved fix.

Additionally, the architecture specification mandates:
1. OpenTelemetry traces, metrics, and structured logs in every service, routed through an OpenTelemetry Collector.
2. Stream processing over telemetry to compute SLIs, SLO error-budget burn rates, and Prometheus metrics.
3. Anomaly detection on request latency, HTTP error rates, and LLM spend spikes.
4. Incident engine providing deterministic alert grouping and root-cause suggestions grounded in Markdown runbooks (`docs/runbooks/`) and past incidents.
5. Safe remediation limited strictly to a fixed 4-action allowlist (`rollback`, `scale`, `cache_flush`, `feature_flag_off`), always requiring human approval and producing an immutable audit log.

## Decision

1. **Telemetry Collection & Processing (`infra/observability/`, `services/telemetry-processor`)**:
   - Every backend service exports OTLP HTTP spans (`OTEL_EXPORTER_OTLP_ENDPOINT`) and emits structured JSON logs correlated with `trace_id` and `span_id`.
   - `otel-collector` receives OTLP telemetry on ports `4317`/`4318`, exposes Prometheus scrape metrics (`8889`), and forwards telemetry envelopes to Redpanda Kafka (`nexus.telemetry.metrics`).
   - `services/telemetry-processor` consumes telemetry events (via Kafka or `POST /api/v1/telemetry/ingest`), aggregates sliding-window SLIs (`error_rate`, `p95_latency_ms`, `ai_spend_usd`, `error_budget_burn_rate`), serves Prometheus `/metrics`, and publishes aggregated windows (`nexus.telemetry.aggregated`).

2. **Hybrid Z-Score + SLO Guardrail Anomaly Detection (`services/anomaly`)**:
   - Uses per-service rolling EWMA/Z-score baselines combined with explicit SLO thresholds (`error_rate > 0.05`, `p95_latency_ms > 800`, or `ai_spend_usd > baseline * 3`) so even cold-start or low-variance baselines catch acute faults without noisy alerts.
   - Emits `anomaly.detected` events (`nexus.anomaly.detected`) carrying a deterministic `fingerprint` (`{service}:{metric_name}`).

3. **Alert Grouping & Runbook RAG (`services/incident-engine`)**:
   - Groups anomalies by `fingerprint` into active `open` incidents (incrementing `anomaly_count` instead of creating alert storms).
   - Indexes Markdown runbooks (`docs/runbooks/*.md`) and resolved past incidents into an in-memory/Postgres hybrid index (keyword overlap + hashed dense vector similarity), synthesizes a `probable_cause` with clickable citations, and files a `pending` remediation proposal.

4. **Strict Allowlisted Remediator & Audit Log (`services/remediator`, `services/core-api`)**:
   - Only `rollback`, `scale`, `cache_flush`, and `feature_flag_off` are permitted; any other action returns HTTP `400`.
   - Proposals stay `pending` until explicitly approved via `POST /api/v1/remediations/{id}/approve`.
   - Execution runs through pluggable drivers (`cache_flush` clears Redis response caches, `feature_flag_off` sets Redis kill-switch keys, `rollback`/`scale` invoke workload orchestration hooks) and writes an append-only row to `remediation_audit_logs` + `nexus.remediation.executed` Kafka topic.

## Consequences

- No autonomous agent or anomaly pipeline can mutate production state or configuration without an explicit human approval step.
- Local development works identically with or without Kubernetes: Redis-backed actions (`cache_flush`, `feature_flag_off`) take live effect immediately in Docker Compose, while `rollback`/`scale` use safe audited dry-run hooks until Kubernetes/ArgoCD drivers are attached in Phase 6.
