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
  doc_epoch: number;
  yjs_state_b64: string | null;
  is_archived: boolean;
  effective_role: WorkspaceRole | null;
  acl_tags: string[];
  created_at: string;
  updated_at: string;
}

export interface CollabTicketResponse {
  ticket: string;
  wsUrl: string;
  role: WorkspaceRole;
  docEpoch: number;
}

export interface PageVersion {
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

export interface PageComment {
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

export interface SearchHit {
  chunk_id: string;
  page_id: string;
  workspace_id: string;
  page_title: string;
  heading: string;
  chunk_index: number;
  snippet: string;
  score: number;
  vector_score: number;
  keyword_score: number;
}

export interface SearchResponse {
  query: string;
  results: SearchHit[];
}

export interface Citation {
  index: number;
  page_id: string;
  page_title: string;
  heading: string;
  snippet: string;
  score: number;
}

export interface ChatResponse {
  answer: string;
  citations: Citation[];
  model: string;
}

export interface MarkdownExport {
  page_id: string;
  title: string;
  markdown: string;
  version: number;
}

export interface AgentProposal {
  id: string;
  page_id: string;
  organization_id: string;
  proposed_by_id: string;
  proposed_by_email: string;
  instruction: string;
  base_version: number;
  proposed_title: string;
  proposed_content_text: string;
  proposed_content_json: Record<string, unknown>;
  rationale: string;
  prompt_version: string;
  model: string;
  status: string;
  reviewed_by_id: string | null;
  reviewed_at: string | null;
  created_at: string;
}

export interface AgentProposeResponse {
  proposal: AgentProposal;
  cached: boolean;
  estimated_cost_usd: number;
}

export interface AiUsageModelBreakdown {
  model: string;
  request_count: number;
  cache_hits: number;
  prompt_tokens: number;
  completion_tokens: number;
  total_cost_usd: number;
  avg_latency_ms: number;
}

export interface AiUsageSummary {
  organization_id: string;
  monthly_budget_usd: number;
  current_month_spend_usd: number;
  remaining_budget_usd: number;
  total_requests: number;
  cache_hits: number;
  cache_hit_rate: number;
  avg_latency_ms: number;
  by_model: AiUsageModelBreakdown[];
}

export interface TenantQuota {
  organization_id: string;
  max_workspaces: number;
  max_pages: number;
  max_requests_per_minute: number;
  monthly_ai_budget_usd: number;
  updated_at: string;
}

export interface ServiceSliSnapshot {
  service: string;
  window_count: number;
  error_count: number;
  error_rate: number;
  avg_latency_ms: number;
  p95_latency_ms: number;
  ai_spend_usd: number;
  error_budget_remaining: number;
  burn_rate: number;
  updated_at: string;
}

export interface RunbookCitation {
  source: string;
  title: string;
  excerpt: string;
  score: number;
}

export interface IncidentRecord {
  id: string;
  fingerprint: string;
  service: string;
  severity: string;
  status: string;
  title: string;
  summary: string;
  probable_cause: string;
  suggested_action: string;
  runbook_citations: RunbookCitation[];
  similar_incident_ids: string[];
  anomaly_count: number;
  proposal_id: string | null;
  first_seen_at: string;
  last_seen_at: string;
  resolved_at: string | null;
  created_at: string;
}

export interface RemediationProposal {
  id: string;
  incident_id: string;
  action: "rollback" | "scale" | "cache_flush" | "feature_flag_off";
  target_service: string;
  parameters: Record<string, unknown>;
  status: string;
  proposed_by: string;
  approved_by_email: string | null;
  approved_at: string | null;
  executed_at: string | null;
  result_summary: string;
  created_at: string;
}

export interface RemediationAuditRecord {
  id: string;
  proposal_id: string;
  incident_id: string;
  action: string;
  target_service: string;
  actor_email: string;
  outcome: string;
  details: Record<string, unknown>;
  trace_id: string | null;
  created_at: string;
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
  issueCollabTicket: (pageId: string) =>
    apiFetch<CollabTicketResponse>("/collab/tickets", {
      method: "POST",
      body: JSON.stringify({ pageId }),
    }),
  listVersions: (pageId: string) => apiFetch<PageVersion[]>(`/pages/${pageId}/versions`),
  createVersion: (pageId: string, snapshot_reason = "manual") =>
    apiFetch<PageVersion>(`/pages/${pageId}/versions`, {
      method: "POST",
      body: JSON.stringify({ snapshot_reason }),
    }),
  restoreVersion: (pageId: string, versionId: string) =>
    apiFetch<PageDocument>(`/pages/${pageId}/versions/${versionId}/restore`, {
      method: "POST",
    }),
  listComments: (pageId: string) => apiFetch<PageComment[]>(`/pages/${pageId}/comments`),
  createComment: (
    pageId: string,
    payload: { body: string; parent_comment_id?: string | null; mentions?: string[] },
  ) =>
    apiFetch<PageComment>(`/pages/${pageId}/comments`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateComment: (
    pageId: string,
    commentId: string,
    payload: { body?: string; is_resolved?: boolean },
  ) =>
    apiFetch<PageComment>(`/pages/${pageId}/comments/${commentId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteComment: async (pageId: string, commentId: string) => {
    const res = await fetch(`/api/proxy/pages/${pageId}/comments/${commentId}`, {
      method: "DELETE",
    });
    if (!res.ok) {
      throw new ApiError(res.status, `Failed to delete comment (${res.status})`);
    }
  },
  exportMarkdown: (pageId: string) => apiFetch<MarkdownExport>(`/pages/${pageId}/export`),
  importMarkdown: (workspaceId: string, payload: { title?: string; markdown: string }) =>
    apiFetch<PageDocument>(`/workspaces/${workspaceId}/pages/import`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  reindexPage: (pageId: string) =>
    apiFetch<{ status: string; page_id: string }>(`/pages/${pageId}/reindex`, {
      method: "POST",
    }),
  aiSearch: (payload: { query: string; top_k?: number; workspace_id?: string | null }) =>
    apiFetch<SearchResponse>("/ai/search", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  aiChat: (payload: { question: string; top_k?: number; workspace_id?: string | null }) =>
    apiFetch<ChatResponse>("/ai/chat", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  aiSummarize: (text: string) =>
    apiFetch<{ result: string; model: string }>("/ai/summarize", {
      method: "POST",
      body: JSON.stringify({ text }),
    }),
  agentPropose: (payload: { page_id: string; instruction: string; organization_id?: string | null }) =>
    apiFetch<AgentProposeResponse>("/ai/agent/propose", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listProposals: (pageId: string) => apiFetch<AgentProposal[]>(`/pages/${pageId}/proposals`),
  approveProposal: (pageId: string, proposalId: string) =>
    apiFetch<AgentProposal>(`/pages/${pageId}/proposals/${proposalId}/approve`, {
      method: "POST",
    }),
  rejectProposal: (pageId: string, proposalId: string) =>
    apiFetch<AgentProposal>(`/pages/${pageId}/proposals/${proposalId}/reject`, {
      method: "POST",
    }),
  getAiUsage: (orgId: string) => apiFetch<AiUsageSummary>(`/orgs/${orgId}/ai-usage`),
  updateOrgBudget: (orgId: string, monthlyAiBudgetUsd: number) =>
    apiFetch<TenantQuota>(`/orgs/${orgId}/quota`, {
      method: "PATCH",
      body: JSON.stringify({ monthly_ai_budget_usd: monthlyAiBudgetUsd }),
    }),
  listSlis: () => apiFetch<ServiceSliSnapshot[]>("/telemetry/slis"),
  injectFault: (payload: {
    service: string;
    fault_type: "error_burst" | "latency_spike" | "ai_spend_spike";
    count?: number;
  }) =>
    apiFetch<{ ingested: number; snapshots: ServiceSliSnapshot[]; anomalies_triggered: unknown[] }>(
      "/telemetry/inject-fault",
      {
        method: "POST",
        body: JSON.stringify(payload),
      },
    ),
  listIncidents: () => apiFetch<IncidentRecord[]>("/incidents"),
  resolveIncident: (incidentId: string) =>
    apiFetch<IncidentRecord>(`/incidents/${incidentId}/resolve`, { method: "POST" }),
  listRemediations: () => apiFetch<RemediationProposal[]>("/remediations"),
  approveRemediation: (proposalId: string) =>
    apiFetch<RemediationProposal>(`/remediations/${proposalId}/approve`, { method: "POST" }),
  rejectRemediation: (proposalId: string) =>
    apiFetch<RemediationProposal>(`/remediations/${proposalId}/reject`, { method: "POST" }),
  listRemediationAudits: () => apiFetch<RemediationAuditRecord[]>("/remediations/audit"),
};

