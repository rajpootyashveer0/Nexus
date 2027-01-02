# Nexus Remediator (`services/remediator`)

Executes safe, allowlisted remediation actions (`rollback`, `scale`, `cache_flush`, `feature_flag_off`) **only after explicit human approval**, updates incident state in `services/incident-engine`, emits `nexus.remediation.executed`, and writes an immutable audit log.

## Endpoints

- `GET /healthz`, `GET /readyz`
- `GET /api/v1/remediations`
- `POST /api/v1/remediations`
- `POST /api/v1/remediations/{proposal_id}/approve`
- `POST /api/v1/remediations/{proposal_id}/reject`
- `GET /api/v1/remediations/audit`
