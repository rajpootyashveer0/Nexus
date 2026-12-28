# ADR 0003: Real-Time Yjs Collaboration, Snapshot Compaction, Comments, and Offline Sync

- **Status:** Accepted
- **Date:** 2026-12-28
- **Phase:** 2 (Real-Time Collaboration)

## Context

Phase 2 requires live multi-editor co-editing with presence and cursors, comments and mentions, version history with restore, offline editing that syncs cleanly on reconnect, and snapshot compaction. Per the design rules, Yjs (CRDTs) must handle collaboration rather than operational transforms.

## Decision

1. **Collab Service (`services/collab`)**:
   - Build as a standalone Node.js + TypeScript WebSocket service (`ws`, `yjs`, `y-protocols`, `lib0`, `ioredis`, OpenTelemetry SDK, `pino` structured logging).
   - Rooms are keyed by `page_id`.
   - Multi-replica synchronization uses Redis pub/sub channels (`nexus:collab:doc:{page_id}` for binary Yjs updates and `nexus:collab:awareness:{page_id}` for cursor/presence updates), tagged with an instance ID so servers do not re-broadcast their own messages.

2. **WebSocket Authentication & RBAC Enforcement**:
   - Browsers cannot send custom `Authorization` headers in native WebSocket handshakes without exposing `HttpOnly` OIDC cookies to JS.
   - Instead, `apps/web` requests a short-lived HMAC-signed **collab ticket** from `gateway` (`POST /api/v1/collab/tickets`) via the existing `HttpOnly` session proxy.
   - `gateway` verifies the OIDC JWT and signs a short-lived ticket (`sub`, `email`, `name`, `pageId`, `exp`) with `INTERNAL_AUTH_SECRET` (or `services/collab` verifies a direct OIDC Bearer token if provided).
   - On WebSocket upgrade, `services/collab` validates the ticket/JWT and queries `core-api` (`GET /api/v1/pages/{page_id}`) using signed internal headers to obtain the caller's live `effective_role` (`owner`, `editor`, or `viewer`) and initial compacted Yjs snapshot (`yjs_state_b64`).
   - If the caller's `effective_role` is `viewer`, `services/collab` allows Sync Step 1/2 reads and awareness broadcasts, and **rejects/drops any Yjs document update frames** (`messageSync` `update` / `syncStep2` write payloads) so read-only enforcement holds at the WebSocket protocol layer.

3. **Snapshot Compaction & Version History**:
   - Each `Page` in PostgreSQL stores its latest compacted `yjs_state` (binary bytea/BLOB), alongside `content_json`, `content_text`, and `version`.
   - `page_versions` stores immutable snapshots (`page_id`, `version_number`, `title`, `yjs_state`, `content_json`, `content_text`, `created_by_id`, `snapshot_reason`, `created_at`).
   - Why PostgreSQL `BYTEA` snapshots for Phase 2 (instead of requiring a separate MinIO/S3 container immediately): it satisfies atomic transactional compaction and version restore with zero extra infra dependencies while keeping an S3 archival interface trivial to plug in later.
   - `services/collab` compacts active rooms via `Y.encodeStateAsUpdate(doc)` on debounced inactivity or update count thresholds (e.g., every 20 updates or 3 seconds of idle) and on last-client disconnect, persisting via `core-api` internal snapshot endpoint (`PUT /api/v1/internal/pages/{page_id}/snapshot`).
   - Restoring a historical version (`POST /api/v1/pages/{page_id}/versions/{version_id}/restore`) updates the page state and triggers a room reset/sync or new snapshot version.

4. **Offline Persistence & Merge (`apps/web`)**:
   - The TipTap editor binds `@tiptap/extension-collaboration` and `@tiptap/extension-collaboration-cursor` to a client `Y.Doc`.
   - `y-indexeddb` (`IndexeddbPersistence`) persists local CRDT updates in browser IndexedDB (`nexus-page-{pageId}`), so edits made while offline survive reloads and automatically merge CRDT-cleanly when `WebsocketProvider` reconnects.

5. **Comments & Mentions (`services/core-api`)**:
   - `page_comments` supports threaded comments (`parent_comment_id`), text selection anchors (`anchor_json`), `@mention` user lists (`mentions`), and resolution status (`is_resolved`).
   - Any `viewer`+ can read comments; `editor`+ can create comments and resolve threads; authors or `owner` can edit/delete comments.

## Consequences

- **Positive:** True CRDT convergence across simultaneous and offline-reconnecting editors; strict RBAC enforced in both `core-api` and `services/collab` WebSocket frames; clean `HttpOnly` cookie compatibility via short-lived collab tickets.
- **Negative / Trade-offs:** Restoring a version while an active Yjs room is open requires broadcasting a new replacement state or incrementing a room epoch (`doc_epoch`) so connected clients reload cleanly without re-merging old pre-restore edits.
