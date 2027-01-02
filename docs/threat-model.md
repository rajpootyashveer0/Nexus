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

## Phase 2 Threats & Mitigations

| Threat | Vector | Mitigation | Verification |
|---|---|---|---|
| Unauthorized WebSocket room join | Connecting to `ws://collab/ws/{page_id}` without access to `page_id` | Short-lived HMAC-signed ticket bound to `page_id` + `core-api` live RBAC check before room join | Collab auth & permission-leak tests returning close code `4401`/`4403` |
| `viewer` mutating CRDT via raw WS frame | Sending crafted Yjs `syncStep2` or `update` binary message over WebSocket | `services/collab` inspects caller role per socket and drops/rejects all Yjs document write frames for `viewer` | Unit & WebSocket integration test verifying `viewer` updates never mutate room `Y.Doc` |
| Cross-tenant comment or version access | Querying `/pages/{id}/comments` or `/pages/{id}/versions` for another tenant's page | All comment and version endpoints enforce `require_page_role` in `core-api` | Permission-leak tests across Tenant A and Tenant B |
| Replaying stolen collab ticket across pages | Using a ticket minted for Page A to join Page B | Ticket payload binds `page_id` + short `exp` (60s); `collab` verifies `ticket.pageId === requestedPageId` | Collab ticket mismatch and expiration tests |

## Phase 3 Threats & Mitigations

| Threat | Vector | Mitigation | Verification |
|---|---|---|---|
| RAG cross-tenant / unauthorized chunk leak | Asking AI chat or search about a private workspace or unshared page | `acl_tags` stored per chunk; ACL filter (`acl_tags && caller_tags`) runs **inside** SQL/OpenSearch query before scoring/reranking/LLM | Adversarial permission-leak suite in `services/ai/tests/test_permission_leaks.py` asserting zero leaks |
| Stale ACLs after permission revocation or new share | Page share added/changed or workspace membership changed | `page.shared` / `index.requested` Kafka events update chunk `acl_tags`; `ai` resolves live caller tags from `core-api` per query | Integration tests verifying shared access & tenant isolation |
| Prompt injection in indexed documents | Malicious instructions inside document chunks attempting to exfiltrate or override system rules | Grounded citation prompt scopes answers strictly to retrieved ACL-filtered chunks; never executes tools in Phase 3 | RAG prompt isolation & citation grounding eval tests |
| AI quality regression on changes | Prompt or retrieval edits degrading `recall@k` or citations | Golden question set + automated CI eval gate blocking PR merge if `recall@k < threshold` or any leak occurs | CI job running `python -m evals.run_evals` on every PR |

## Phase 4 Threats & Mitigations

| Threat | Vector | Mitigation | Verification |
|---|---|---|---|
| Unapproved AI agent page modification | Agent service directly calling `PATCH /pages/{id}` or mutating DB without user review | Agent only creates `pending` rows in `agent_edit_proposals`; `pages` updates exclusively via `POST .../proposals/{id}/approve` | Integration test verifying `pages` unchanged until explicit `approve` call |
| `viewer` approving or proposing agent edits | Viewer calling proposal creation or approval endpoints | Both `create_proposal` and `approve/reject_proposal` enforce `WorkspaceRole.EDITOR` via `require_page_role` | RBAC tests asserting `403 Forbidden` for `viewer` and cross-tenant callers |
| Tenant AI budget exhaustion / cost DoS | Flooding `/ai/chat` or `/ai/agent/propose` beyond monthly org limit | `LLMRouter` checks org monthly spend vs `monthly_ai_budget_usd` prior to uncached LLM execution (`402`) | Budget enforcement tests verifying overspend blocked before LLM call |
| Cross-tenant cache poisoning | User in Tenant B receiving cached answer generated from Tenant A private docs | Cache keys include `caller_acl_tags` hash (or scope to retrieved authorized chunk IDs + org) | Cache isolation checks across tenants |

## Phase 5 Threats & Mitigations

| Threat | Vector | Mitigation | Verification |
|---|---|---|---|
| Unapproved or arbitrary infrastructure remediation | Compromised anomaly/incident pipeline executing destructive shell or cluster commands automatically | `services/remediator` enforces a strict 4-action allowlist (`rollback`, `scale`, `cache_flush`, `feature_flag_off`) and requires explicit operator approval (`POST .../approve`) before execution | Unit & integration tests verifying arbitrary actions return `400` and `pending` proposals never auto-execute |
| Missing accountability / tampering with remediation history | Executing fixes without traceability or deleting action history | Every approval, rejection, and execution writes an immutable append-only row in `remediation_audit_logs` + `nexus.remediation.executed` Kafka event with actor identity & `trace_id` | Audit log tests verifying immutable entries after approve/reject |
| Forged remediation approval headers | Sending spoofed `X-Nexus-*` headers directly to `remediator` bypassing `gateway` | `remediator` verifies HMAC-signed internal gateway headers (`X-Nexus-Signature`) or signed bearer JWT when `INTERNAL_AUTH_SECRET` is configured | Auth tests verifying spoofed/missing credentials are rejected (`401`/`403`) |


