# Nexus Incident Engine (`services/incident-engine`)

Groups incoming anomaly events by deterministic `fingerprint`, runs hybrid RAG over `docs/runbooks/*.md` plus resolved past incidents to determine probable root cause and citations, and creates a `pending` allowlisted remediation proposal in `services/remediator` (never auto-executing fixes).

## Endpoints

- `GET /healthz`, `GET /readyz`
- `GET /api/v1/incidents`
- `GET /api/v1/incidents/{incident_id}`
- `GET /api/v1/incidents/runbooks`
- `POST /api/v1/incidents/ingest-anomaly`
- `POST /api/v1/incidents/{incident_id}/mitigate`
- `POST /api/v1/incidents/{incident_id}/resolve`
