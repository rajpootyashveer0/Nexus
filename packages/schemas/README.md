# Nexus Event Schemas

Versioned Kafka event schemas (JSON Schema + Avro) used across producers (`core-api`, `ai`) and consumers (`indexer`, `usage`):

- `events/v1/page.updated.schema.json`
- `events/v1/page.shared.schema.json`
- `events/v1/index.requested.schema.json`
- `events/v1/usage.logged.schema.json`
- `events/v1/telemetry.metric.schema.json`
- `events/v1/anomaly.detected.schema.json`
- `events/v1/remediation.executed.schema.json`

## Schema Rules

1. Never break backward compatibility within a `v1` event: only add optional fields with defaults.
2. Breaking changes require a new version directory (`events/v2/`).
3. Register schemas with Schema Registry in local/CI environments via `packages/schemas/register_schemas.py`.
