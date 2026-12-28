/**
 * Shared TypeScript contracts aligned with Core API OpenAPI schema (`/openapi.json`).
 * Regenerate `core-api.d.ts` via `npm run generate --workspace=packages/api-types`
 * when Core API is running locally.
 */

export type OrgRole = "owner" | "admin" | "member";
export type WorkspaceRole = "owner" | "editor" | "viewer";
export type ShareRole = "editor" | "viewer";

export interface UserResponse {
  id: string;
  oidc_subject: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface TenantQuotaResponse {
  organization_id: string;
  max_workspaces: number;
  max_pages: number;
  max_requests_per_minute: number;
  updated_at: string;
}

export interface OrganizationResponse {
  id: string;
  name: string;
  slug: string;
  role: OrgRole | null;
  created_at: string;
}

export interface WorkspaceResponse {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  description: string | null;
  role: WorkspaceRole | null;
  created_at: string;
  updated_at: string;
}

export interface PageResponse {
  id: string;
  workspace_id: string;
  parent_id: string | null;
  title: string;
  content_json: Record<string, unknown>;
  content_text: string;
  version: number;
  doc_epoch: number;
  yjs_state_b64: string | null;
  is_archived: boolean;
  effective_role: WorkspaceRole | null;
  acl_tags: string[];
  created_at: string;
  updated_at: string;
}

export interface PageVersionResponse {
  id: string;
  page_id: string;
  version_number: number;
  title: string;
  content_json: Record<string, unknown>;
  content_text: string;
  has_yjs_state: boolean;
  snapshot_reason: string;
  created_by_id: string;
  created_by_email: string;
  created_at: string;
}

export interface PageCommentResponse {
  id: string;
  page_id: string;
  parent_comment_id: string | null;
  author_id: string;
  author_email: string;
  author_name: string;
  body: string;
  anchor_json: Record<string, unknown> | null;
  mentions: string[];
  is_resolved: boolean;
  resolved_by_id: string | null;
  resolved_at: string | null;
  created_at: string;
  updated_at: string;
}
