# Nexus API Gateway

Edge API Gateway handling OIDC JWT validation (JWKS), Redis-backed per-user/tenant rate limiting, OpenTelemetry tracing, structured logging, and HMAC-signed identity forwarding to internal services.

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

- `PORT` (default `8080`)
- `CORE_API_URL` (default `http://localhost:8000`)
- `REDIS_URL` (default `redis://localhost:6379/0`)
- `OIDC_ISSUER_URL`, `OIDC_JWKS_URL`, `OIDC_AUDIENCE`
- `INTERNAL_AUTH_SECRET`
- `RATE_LIMIT_MAX_RPM` (default `120`)
- `CORS_ORIGIN` (default `http://localhost:3000`)
- `OTEL_EXPORTER_OTLP_ENDPOINT`

