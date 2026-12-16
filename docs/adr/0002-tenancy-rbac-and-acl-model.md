# ADR 0002: Multi-Tenancy, RBAC, and Page ACL Model

- **Status:** Accepted
- **Date:** 2026-12-16
- **Phase:** 1 (Foundations)

## Context

Nexus is a multi-tenant knowledge workspace supporting organizations, workspaces, roles (`owner`, `editor`, `viewer`), page-level sharing, and per-tenant quotas. In Phase 3, AI RAG queries must filter chunks **inside** the search query using ACL tags and never leak unauthorized content. Defining the tenancy and permission model cleanly in Phase 1 avoids painful schema and authorization rewrites later.

## Decision

1. **Tenant & Resource Hierarchy**:
   - `organizations` (the billing/quota tenant boundary)
     - `organization_memberships` (`owner`, `admin`, `member`)
     - `tenant_quotas` (per-org limits: `max_workspaces`, `max_pages`, `max_requests_per_minute`, and future `max_ai_tokens_per_month`)
     - `workspaces` (belong to one `organization`)
       - `workspace_memberships` (`owner`, `editor`, `viewer`)
       - `pages` (belong to one `workspace`, optional `parent_id` for page tree)
         - `page_shares` (explicit per-user or workspace-link access overrides: `editor` or `viewer`)

2. **Effective Permission Resolution**:
   - A user has access to a page if:
     1. They are a member of the containing workspace (`owner` -> full control including manage members & delete; `editor` -> create/edit pages; `viewer` -> read-only), OR
     2. They have an explicit `page_shares` grant on that page (granting `viewer` or `editor` on that specific page, even if they are not a workspace member).
   - If both exist, the higher privilege applies (`owner` > `editor` > `viewer`).
   - Organization `owner` can create/delete workspaces and manage organization quotas/members, while workspace access still checks explicit workspace membership or org-owner bootstrap on workspace creation.

3. **Gateway & Core API Enforcement**:
   - `services/gateway` authenticates the JWT, enforces per-user/per-org rate limits via Redis, and forwards the validated identity to `core-api`.
   - `services/core-api` performs **defense-in-depth** RBAC verification via a centralized permission service (`app/permissions/checker.py`) on every workspace and page endpoint, never trusting unverified client headers alone.

4. **Forward Compatibility for Phase 3 ACL Tags**:
   - Every page exposes a deterministic ACL tag set (e.g. `org:<org_id>`, `ws:<workspace_id>`, `user:<user_id>` for explicit page shares), ready for indexing workers in Phase 3.

## Consequences

- **Positive:** Clear tenant isolation, single centralized permission checker in `core-api`, and direct compatibility with Phase 3 search ACL tags.
- **Negative / Trade-offs:** Requires joining `workspace_memberships` and `page_shares` when resolving page access; indexed appropriately in PostgreSQL.

