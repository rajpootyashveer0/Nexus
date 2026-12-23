# Local Development Stack

Start all Phase 1 services (`postgres`, `redis`, `dex`, `core-api`, `gateway`, `web`):

```bash
cp ../../.env.example ../../.env
docker compose up --build
```

Then open `http://localhost:3000` and sign in via OIDC (Dex).

## Dev Test Accounts (Local Only)

`dex-config.yaml` includes static local accounts (`owner@nexus.local`, `editor@nexus.local`, `viewer@nexus.local`, password: `NexusDev#2026!`) for manual OIDC testing. Replace Dex with your production OIDC provider before any non-local deployment.

