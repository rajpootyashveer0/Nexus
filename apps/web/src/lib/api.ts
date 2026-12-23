import type { WorkspaceRole } from "./rbac";

export interface UserProfile {
  id: string;
  oidc_subject: string;
  email: string;
  display_name: string;
  created_at: string;
}

export interface Organization {
  id: string;
  name: string;
  slug: string;
  role: "owner" | "admin" | "member" | null;
  created_at: string;
}

export interface Workspace {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  description: string | null;
  role: WorkspaceRole | null;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceMember {
  user_id: string;
  email: string;
  display_name: string;
  role: WorkspaceRole;
  created_at: string;
}

export interface PageDocument {
  id: string;
  workspace_id: string;
  parent_id: string | null;
  title: string;
  content_json: Record<string, unknown>;
  content_text: string;
  version: number;
  is_archived: boolean;
  effective_role: WorkspaceRole | null;
  acl_tags: string[];
  created_at: string;
  updated_at: string;
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`/api/proxy${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
  });

  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new ApiError(res.status, detail);
  }

  return (await res.json()) as T;
}

export const api = {
  me: () => apiFetch<UserProfile>("/me"),
  listOrgs: () => apiFetch<Organization[]>("/orgs"),
  createOrg: (payload: { name: string; slug: string }) =>
    apiFetch<Organization>("/orgs", { method: "POST", body: JSON.stringify(payload) }),
  listWorkspaces: (orgId: string) => apiFetch<Workspace[]>(`/orgs/${orgId}/workspaces`),
  createWorkspace: (orgId: string, payload: { name: string; slug: string; description?: string }) =>
    apiFetch<Workspace>(`/orgs/${orgId}/workspaces`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listWorkspaceMembers: (workspaceId: string) =>
    apiFetch<WorkspaceMember[]>(`/workspaces/${workspaceId}/members`),
  addWorkspaceMember: (workspaceId: string, payload: { email: string; role: WorkspaceRole }) =>
    apiFetch<WorkspaceMember>(`/workspaces/${workspaceId}/members`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listPages: (workspaceId: string) => apiFetch<PageDocument[]>(`/workspaces/${workspaceId}/pages`),
  createPage: (workspaceId: string, payload: { title: string; parent_id?: string | null }) =>
    apiFetch<PageDocument>(`/workspaces/${workspaceId}/pages`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  getPage: (pageId: string) => apiFetch<PageDocument>(`/pages/${pageId}`),
  updatePage: (
    pageId: string,
    payload: {
      title?: string;
      content_json?: Record<string, unknown>;
      content_text?: string;
      expected_version?: number;
    },
  ) =>
    apiFetch<PageDocument>(`/pages/${pageId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  sharePage: (pageId: string, payload: { email: string; role: "editor" | "viewer" }) =>
    apiFetch(`/pages/${pageId}/shares`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
};

