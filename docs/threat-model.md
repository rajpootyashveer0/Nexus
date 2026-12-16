# Nexus Threat Model

## Scope

This document tracks security boundaries, assets, threats, and mitigations across Nexus phases. Updated at the end of each phase.

## Key Assets

1. **Tenant Knowledge Data**: Page contents, file uploads, version history, and vector/search indices.
2. **Identity & Access Tokens**: OIDC ID/access tokens, JWKS keys, session credentials.
3. **Tenancy & Quota Controls**: Organization boundaries, workspace roles (`owner`, `editor`, `viewer`), page shares, per-tenant quotas.
4. **LLM & Ops Control Plane (Phases 3–5)**: AI budgets, remediation actions, audit logs.

## Phase 1 Threats & Mitigations

| Threat | Vector | Mitigation | Verification |
|---|---|---|---|
| Cross-tenant data access (IDOR) | Guessing or tampering with `org_id`, `workspace_id`, or `page_id` | Centralized RBAC checker in `core-api` validates authenticated `user_id` membership/share on every query; UUIDv4 primary keys | Integration & permission-leak tests verifying 403/404 across tenants |
| Privilege escalation (`viewer` editing page) | Calling `PATCH /pages/{id}` directly against API bypassing UI | UI disables editor for `viewer`, AND `core-api` enforces `editor`/`owner` role on all write routes | Unit + API integration tests for `viewer`, `editor`, `owner` |
| Forged JWT / header spoofing | Sending forged JWT or raw `X-Nexus-User-Id` directly to `core-api` | `gateway` verifies RS256 JWT via OIDC JWKS; `core-api` validates internal gateway shared-secret/JWT signature or bearer token directly | Gateway & Core API auth tests with invalid/expired/tampered JWTs |
| Rate-limit / quota exhaustion | Flooding API or creating unbounded workspaces/pages | Redis sliding-window rate limiter in `gateway`; DB-enforced `tenant_quotas` in `core-api` | Rate-limit and quota-exceeded tests returning `429` / `403` |
| Hard-coded secrets in repo | Committing `.env`, keys, or DB passwords | `.gitignore` blocks `.env*`; all config read from env vars; CI secret/lint checks | CI checks & `.env.example` templates only |

