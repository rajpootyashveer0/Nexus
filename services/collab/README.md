# Nexus Collab Service

Real-time CRDT collaboration service powered by **Yjs**, WebSockets, Redis pub/sub multi-instance fanout, RBAC enforcement, and debounced snapshot compaction.

## Local Development

```bash
npm install
npm run dev
```

## Testing & Typecheck

```bash
npm run lint
npm run build
npm test
```

## Environment Variables

- `PORT` (default `8081`)
- `CORE_API_URL` (default `http://localhost:8000`)
- `REDIS_URL` (default `redis://localhost:6379/0`)
- `INTERNAL_AUTH_SECRET` (required in production for ticket verification & Core API signing)
- `COMPACTION_DEBOUNCE_MS` (default `2500`)
- `COMPACTION_UPDATE_THRESHOLD` (default `20`)
- `OTEL_EXPORTER_OTLP_ENDPOINT`
