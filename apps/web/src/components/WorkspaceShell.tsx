"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bot,
  Building2,
  Coins,
  Download,
  FileText,
  FolderKanban,
  LogOut,
  Plus,
  Shield,
  Upload,
  Users,
} from "lucide-react";
import { useEffect, useState } from "react";
import { api, ApiError } from "@/lib/api";
import { canEditPage, canManageWorkspace, type WorkspaceRole } from "@/lib/rbac";
import { AiAssistantPanel } from "./AiAssistantPanel";
import { OpsIncidentsPanel } from "./OpsIncidentsPanel";
import { PageEditor } from "./PageEditor";

function slugify(value: string): string {
  return value
    .toLowerCase()
    .trim()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
}

export function WorkspaceShell() {
  const queryClient = useQueryClient();
  const [selectedOrgId, setSelectedOrgId] = useState<string | null>(null);
  const [selectedWsId, setSelectedWsId] = useState<string | null>(null);
  const [selectedPageId, setSelectedPageId] = useState<string | null>(null);

  const [newOrgName, setNewOrgName] = useState("");
  const [newWsName, setNewWsName] = useState("");
  const [newPageTitle, setNewPageTitle] = useState("");
  const [memberEmail, setMemberEmail] = useState("");
  const [memberRole, setMemberRole] = useState<WorkspaceRole>("editor");
  const [showMembers, setShowMembers] = useState(false);
  const [showAiPanel, setShowAiPanel] = useState(false);
  const [showAiUsage, setShowAiUsage] = useState(false);
  const [showOpsPanel, setShowOpsPanel] = useState(false);
  const [budgetInput, setBudgetInput] = useState("");
  const [saveError, setSaveError] = useState<string | null>(null);

  const meQuery = useQuery({ queryKey: ["me"], queryFn: api.me });
  const orgsQuery = useQuery({
    queryKey: ["orgs"],
    queryFn: api.listOrgs,
    enabled: meQuery.isSuccess,
  });

  useEffect(() => {
    if (orgsQuery.data && orgsQuery.data.length > 0 && !selectedOrgId) {
      setSelectedOrgId(orgsQuery.data[0].id);
    }
  }, [orgsQuery.data, selectedOrgId]);

  const workspacesQuery = useQuery({
    queryKey: ["workspaces", selectedOrgId],
    queryFn: () => api.listWorkspaces(selectedOrgId!),
    enabled: Boolean(selectedOrgId),
  });

  useEffect(() => {
    if (workspacesQuery.data && workspacesQuery.data.length > 0) {
      const stillValid = workspacesQuery.data.some((w) => w.id === selectedWsId);
      if (!stillValid) {
        setSelectedWsId(workspacesQuery.data[0].id);
      }
    } else {
      setSelectedWsId(null);
    }
  }, [workspacesQuery.data, selectedWsId]);

  const pagesQuery = useQuery({
    queryKey: ["pages", selectedWsId],
    queryFn: () => api.listPages(selectedWsId!),
    enabled: Boolean(selectedWsId),
  });

  useEffect(() => {
    if (pagesQuery.data && pagesQuery.data.length > 0) {
      const stillValid = pagesQuery.data.some((p) => p.id === selectedPageId);
      if (!stillValid) {
        setSelectedPageId(pagesQuery.data[0].id);
      }
    } else {
      setSelectedPageId(null);
    }
  }, [pagesQuery.data, selectedPageId]);

  const activePageQuery = useQuery({
    queryKey: ["page", selectedPageId],
    queryFn: () => api.getPage(selectedPageId!),
    enabled: Boolean(selectedPageId),
  });

  const membersQuery = useQuery({
    queryKey: ["members", selectedWsId],
    queryFn: () => api.listWorkspaceMembers(selectedWsId!),
    enabled: Boolean(selectedWsId) && showMembers,
  });

  const aiUsageQuery = useQuery({
    queryKey: ["ai-usage", selectedOrgId],
    queryFn: () => api.getAiUsage(selectedOrgId!),
    enabled: Boolean(selectedOrgId) && showAiUsage,
  });

  const updateBudgetMutation = useMutation({
    mutationFn: (amountUsd: number) => api.updateOrgBudget(selectedOrgId!, amountUsd),
    onSuccess: () => {
      setBudgetInput("");
      queryClient.invalidateQueries({ queryKey: ["ai-usage", selectedOrgId] });
    },
  });

  const createOrgMutation = useMutation({
    mutationFn: api.createOrg,
    onSuccess: (org) => {
      queryClient.invalidateQueries({ queryKey: ["orgs"] });
      setSelectedOrgId(org.id);
      setNewOrgName("");
    },
  });

  const createWsMutation = useMutation({
    mutationFn: (payload: { name: string; slug: string }) =>
      api.createWorkspace(selectedOrgId!, payload),
    onSuccess: (ws) => {
      queryClient.invalidateQueries({ queryKey: ["workspaces", selectedOrgId] });
      setSelectedWsId(ws.id);
      setNewWsName("");
    },
  });

  const createPageMutation = useMutation({
    mutationFn: (title: string) => api.createPage(selectedWsId!, { title }),
    onSuccess: (page) => {
      queryClient.invalidateQueries({ queryKey: ["pages", selectedWsId] });
      setSelectedPageId(page.id);
      setNewPageTitle("");
    },
  });

  const updatePageMutation = useMutation({
    mutationFn: (payload: {
      title: string;
      content_json: Record<string, unknown>;
      content_text: string;
      expected_version: number;
    }) => api.updatePage(selectedPageId!, payload),
    onSuccess: (updated) => {
      setSaveError(null);
      queryClient.setQueryData(["page", updated.id], updated);
      queryClient.invalidateQueries({ queryKey: ["pages", selectedWsId] });
    },
    onError: (err) => {
      setSaveError(err instanceof Error ? err.message : "Failed to save page");
    },
  });

  const addMemberMutation = useMutation({
    mutationFn: (payload: { email: string; role: WorkspaceRole }) =>
      api.addWorkspaceMember(selectedWsId!, payload),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["members", selectedWsId] });
      setMemberEmail("");
    },
  });

  const importMarkdownMutation = useMutation({
    mutationFn: (markdown: string) => api.importMarkdown(selectedWsId!, { markdown }),
    onSuccess: (page) => {
      queryClient.invalidateQueries({ queryKey: ["pages", selectedWsId] });
      setSelectedPageId(page.id);
    },
  });

  if (meQuery.isLoading) {
    return (
      <div className="flex min-h-screen items-center justify-center text-slate-400">
        Loading Nexus workspace...
      </div>
    );
  }

  if (meQuery.isError) {
    const isUnauth = meQuery.error instanceof ApiError && meQuery.error.status === 401;
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-950 p-6">
        <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900/70 p-8 shadow-2xl">
          <div className="mb-4 inline-flex items-center gap-2 rounded-full bg-indigo-500/10 px-3 py-1 text-xs font-medium text-indigo-300">
            <Shield className="h-3.5 w-3.5" /> Nexus Knowledge Workspace
          </div>
          <h1 className="text-2xl font-bold text-slate-50">Sign in to Nexus</h1>
          <p className="mt-2 text-sm text-slate-400">
            {isUnauth
              ? "Authenticate via OIDC to access your organizations, workspaces, and collaborative pages."
              : meQuery.error.message}
          </p>
          <a
            href="/api/auth/login"
            className="mt-6 flex w-full items-center justify-center rounded-xl bg-indigo-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-indigo-500"
          >
            Continue with OIDC Sign-In
          </a>
        </div>
      </div>
    );
  }

  const activeWorkspace = workspacesQuery.data?.find((w) => w.id === selectedWsId) ?? null;
  const activeOrg = orgsQuery.data?.find((o) => o.id === selectedOrgId) ?? null;

  return (
    <div className="flex h-screen overflow-hidden bg-slate-950 text-slate-100">
      <aside className="flex w-72 flex-col border-r border-slate-800 bg-slate-900/40">
        <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
          <div>
            <p className="text-sm font-semibold text-slate-100">Nexus</p>
            <p className="text-xs text-slate-400">{meQuery.data?.email}</p>
          </div>
          <button
            type="button"
            onClick={async () => {
              await fetch("/api/auth/logout", { method: "POST" });
              window.location.reload();
            }}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
            title="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>

        <div className="space-y-4 overflow-y-auto p-4">
          {/* Organizations */}
          <div>
            <label className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
              <Building2 className="h-3.5 w-3.5" /> Organization
            </label>
            <select
              value={selectedOrgId ?? ""}
              onChange={(e) => setSelectedOrgId(e.target.value || null)}
              className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-sm text-slate-100"
            >
              {orgsQuery.data?.map((org) => (
                <option key={org.id} value={org.id}>
                  {org.name} ({org.role})
                </option>
              ))}
            </select>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const slug = slugify(newOrgName);
                if (newOrgName.trim() && slug) {
                  createOrgMutation.mutate({ name: newOrgName.trim(), slug });
                }
              }}
              className="mt-2 flex gap-1.5"
            >
              <input
                type="text"
                value={newOrgName}
                onChange={(e) => setNewOrgName(e.target.value)}
                placeholder="New org name"
                className="flex-1 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 placeholder-slate-600"
              />
              <button
                type="submit"
                className="rounded-lg bg-slate-800 px-2 py-1 text-xs text-slate-200 hover:bg-slate-700"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </form>
          </div>

          {/* Workspaces */}
          {selectedOrgId && (
            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <span className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                  <FolderKanban className="h-3.5 w-3.5" /> Workspaces
                </span>
                {activeWorkspace && (
                  <button
                    type="button"
                    onClick={() => setShowMembers((v) => !v)}
                    className="inline-flex items-center gap-1 text-xs text-indigo-400 hover:text-indigo-300"
                  >
                    <Users className="h-3 w-3" /> Members
                  </button>
                )}
              </div>
              <div className="space-y-1">
                {workspacesQuery.data?.map((ws) => (
                  <button
                    key={ws.id}
                    type="button"
                    onClick={() => setSelectedWsId(ws.id)}
                    className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-sm transition ${
                      ws.id === selectedWsId
                      ? "bg-indigo-600/20 text-indigo-200"
                      : "text-slate-300 hover:bg-slate-800/70"
                      }`}
                  >
                    <span className="truncate">{ws.name}</span>
                    <span className="text-[11px] uppercase text-slate-500">{ws.role}</span>
                  </button>
                ))}
              </div>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const slug = slugify(newWsName);
                  if (newWsName.trim() && slug) {
                    createWsMutation.mutate({ name: newWsName.trim(), slug });
                  }
                }}
                className="mt-2 flex gap-1.5"
              >
                <input
                  type="text"
                  value={newWsName}
                  onChange={(e) => setNewWsName(e.target.value)}
                  placeholder="New workspace"
                  className="flex-1 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 placeholder-slate-600"
                />
                <button
                  type="submit"
                  className="rounded-lg bg-slate-800 px-2 py-1 text-xs text-slate-200 hover:bg-slate-700"
                >
                  <Plus className="h-3.5 w-3.5" />
                </button>
              </form>
            </div>
          )}

          {/* Pages */}
          {selectedWsId && (
            <div>
              <span className="mb-1.5 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
                <FileText className="h-3.5 w-3.5" /> Pages
              </span>
              <div className="space-y-1">
                {pagesQuery.data?.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => setSelectedPageId(p.id)}
                    className={`flex w-full items-center rounded-lg px-2.5 py-1.5 text-left text-sm transition ${p.id === selectedPageId
                      ? "bg-slate-800 text-slate-100"
                      : "text-slate-400 hover:bg-slate-800/60 hover:text-slate-200"
                      }`}
                  >
                    <span className="truncate">{p.title}</span>
                  </button>
                ))}
              </div>
              {canEditPage(activeWorkspace?.role) && (
                <>
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (newPageTitle.trim()) {
                        createPageMutation.mutate(newPageTitle.trim());
                      }
                    }}
                    className="mt-2 flex gap-1.5"
                  >
                    <input
                      type="text"
                      value={newPageTitle}
                      onChange={(e) => setNewPageTitle(e.target.value)}
                      placeholder="New page title"
                      className="flex-1 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-200 placeholder-slate-600"
                    />
                    <button
                      type="submit"
                      className="rounded-lg bg-indigo-600 px-2 py-1 text-xs text-white hover:bg-indigo-500"
                    >
                      <Plus className="h-3.5 w-3.5" />
                    </button>
                  </form>

                  <label className="mt-2 flex cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-slate-800 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800">
                    <Upload className="h-3.5 w-3.5" /> Import Markdown
                    <input
                      type="file"
                      accept=".md,.markdown,.txt"
                      className="hidden"
                      onChange={async (e) => {
                        const file = e.target.files?.[0];
                        if (!file) return;
                        const text = await file.text();
                        importMarkdownMutation.mutate(text);
                        e.target.value = "";
                      }}
                    />
                  </label>
                </>
              )}
            </div>
          )}

          <div className="pt-2">
            <button
              type="button"
              onClick={() => setShowAiPanel((v) => !v)}
              className={`flex w-full items-center justify-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition ${showAiPanel
                ? "border-indigo-500 bg-indigo-600/20 text-indigo-200"
                : "border-slate-700 bg-slate-950 text-slate-200 hover:bg-slate-800"
                }`}
            >
              <Bot className="h-4 w-4 text-indigo-400" /> Search & AI Assistant
            </button>

            {selectedOrgId && (
              <button
                type="button"
                onClick={() => setShowAiUsage((v) => !v)}
                className={`mt-2 flex w-full items-center justify-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                  showAiUsage
                    ? "border-emerald-500 bg-emerald-600/20 text-emerald-200"
                    : "border-slate-700 bg-slate-950 text-slate-200 hover:bg-slate-800"
                }`}
              >
                <Coins className="h-4 w-4 text-emerald-400" /> AI Budgets & Usage
              </button>
            )}

            <button
              type="button"
              onClick={() => setShowOpsPanel((v) => !v)}
              className={`mt-2 flex w-full items-center justify-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition ${
                showOpsPanel
                  ? "border-rose-500 bg-rose-600/20 text-rose-200"
                  : "border-slate-700 bg-slate-950 text-slate-200 hover:bg-slate-800"
              }`}
            >
              <Activity className="h-4 w-4 text-rose-400" /> Ops & Incidents
            </button>

            {selectedPageId && (
              <button
                type="button"
                onClick={async () => {
                  const exp = await api.exportMarkdown(selectedPageId);
                  const blob = new Blob([exp.markdown], { type: "text/markdown" });
                  const url = URL.createObjectURL(blob);
                  const a = document.createElement("a");
                  a.href = url;
                  a.download = `${slugify(exp.title) || "page"}.md`;
                  a.click();
                  URL.revokeObjectURL(url);
                }}
                className="mt-2 flex w-full items-center justify-center gap-2 rounded-lg border border-slate-800 bg-slate-950 px-3 py-1.5 text-xs text-slate-300 hover:bg-slate-800"
              >
                <Download className="h-3.5 w-3.5" /> Export Markdown
              </button>
            )}
          </div>
        </div>
      </aside>

      <main className="flex flex-1 overflow-hidden">
        <div className="flex flex-1 flex-col overflow-hidden">
        {showOpsPanel && <OpsIncidentsPanel onClose={() => setShowOpsPanel(false)} />}
        {showAiUsage && selectedOrgId && (
          <div className="border-b border-slate-800 bg-slate-900/60 px-6 py-4">
            <div className="flex items-center justify-between">
              <h2 className="flex items-center gap-2 text-sm font-semibold text-slate-200">
                <Coins className="h-4 w-4 text-emerald-400" />
                AI Cost & Budget Dashboard — {activeOrg?.name ?? "Organization"}
              </h2>
              <button
                type="button"
                onClick={() => setShowAiUsage(false)}
                className="text-xs text-slate-400 hover:text-slate-200"
              >
                Close
              </button>
            </div>
            {aiUsageQuery.data ? (
              <div className="mt-3 space-y-3">
                <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <p className="text-[10px] uppercase text-slate-400">Monthly Budget</p>
                    <p className="text-sm font-semibold text-slate-100">
                      ${aiUsageQuery.data.monthly_budget_usd.toFixed(2)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <p className="text-[10px] uppercase text-slate-400">Current Spend</p>
                    <p className="text-sm font-semibold text-amber-300">
                      ${aiUsageQuery.data.current_month_spend_usd.toFixed(4)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <p className="text-[10px] uppercase text-slate-400">Remaining</p>
                    <p className="text-sm font-semibold text-emerald-300">
                      ${aiUsageQuery.data.remaining_budget_usd.toFixed(4)}
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <p className="text-[10px] uppercase text-slate-400">Cache Hit Rate</p>
                    <p className="text-sm font-semibold text-indigo-300">
                      {(aiUsageQuery.data.cache_hit_rate * 100).toFixed(1)}% (
                      {aiUsageQuery.data.cache_hits}/{aiUsageQuery.data.total_requests})
                    </p>
                  </div>
                  <div className="rounded-lg border border-slate-800 bg-slate-950 p-2.5">
                    <p className="text-[10px] uppercase text-slate-400">Avg Latency</p>
                    <p className="text-sm font-semibold text-slate-100">
                      {aiUsageQuery.data.avg_latency_ms.toFixed(1)} ms
                    </p>
                  </div>
                </div>

                {aiUsageQuery.data.by_model.length > 0 && (
                  <div className="flex flex-wrap gap-2">
                    {aiUsageQuery.data.by_model.map((m) => (
                      <span
                        key={m.model}
                        className="rounded-md border border-slate-800 bg-slate-950 px-2.5 py-1 text-xs text-slate-300"
                      >
                        <strong>{m.model}</strong>: {m.request_count} req · $
                        {m.total_cost_usd.toFixed(4)} · {m.avg_latency_ms.toFixed(1)} ms
                      </span>
                    ))}
                  </div>
                )}

                {activeOrg?.role === "owner" && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const val = Number(budgetInput);
                      if (!Number.isNaN(val) && val >= 0) {
                        updateBudgetMutation.mutate(val);
                      }
                    }}
                    className="flex flex-wrap items-center gap-2"
                  >
                    <input
                      type="number"
                      step="0.01"
                      min="0"
                      value={budgetInput}
                      onChange={(e) => setBudgetInput(e.target.value)}
                      placeholder="New monthly budget (USD)"
                      className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
                    />
                    <button
                      type="submit"
                      disabled={updateBudgetMutation.isPending}
                      className="rounded-lg bg-emerald-600 px-3 py-1 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                    >
                      Update Budget
                    </button>
                  </form>
                )}
              </div>
            ) : (
              <p className="mt-2 text-xs text-slate-400">Loading AI usage metrics...</p>
            )}
          </div>
        )}

          {showMembers && activeWorkspace && (
            <div className="border-b border-slate-800 bg-slate-900/60 px-6 py-4">
              <div className="flex items-center justify-between">
                <h2 className="text-sm font-semibold text-slate-200">
                  Members — {activeWorkspace.name}
                </h2>
                <button
                  type="button"
                  onClick={() => setShowMembers(false)}
                  className="text-xs text-slate-400 hover:text-slate-200"
                >
                  Close
                </button>
              </div>
              <div className="mt-2 flex flex-wrap gap-2">
                {membersQuery.data?.map((m) => (
                  <span
                    key={m.user_id}
                    className="rounded-md border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-300"
                  >
                    {m.email} · <strong>{m.role}</strong>
                  </span>
                ))}
              </div>
              {canManageWorkspace(activeWorkspace.role) && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (memberEmail.trim()) {
                      addMemberMutation.mutate({ email: memberEmail.trim(), role: memberRole });
                    }
                  }}
                  className="mt-3 flex flex-wrap items-center gap-2"
                >
                  <input
                    type="email"
                    value={memberEmail}
                    onChange={(e) => setMemberEmail(e.target.value)}
                    placeholder="teammate@company.com"
                    className="rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1 text-xs text-slate-200"
                  />
                  <select
                    value={memberRole}
                    onChange={(e) => setMemberRole(e.target.value as WorkspaceRole)}
                    className="rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-xs text-slate-200"
                  >
                    <option value="editor">editor</option>
                    <option value="viewer">viewer</option>
                    <option value="owner">owner</option>
                  </select>
                  <button
                    type="submit"
                    className="rounded-lg bg-indigo-600 px-3 py-1 text-xs font-medium text-white hover:bg-indigo-500"
                  >
                    Assign Role
                  </button>
                </form>
              )}
            </div>
          )}

          {activePageQuery.data && meQuery.data ? (
            <PageEditor
              key={`${activePageQuery.data.id}:${activePageQuery.data.doc_epoch}`}
              page={activePageQuery.data}
              currentUser={meQuery.data}
              onSave={async (payload) => {
                await updatePageMutation.mutateAsync(payload);
              }}
              onVersionRestored={() => {
                queryClient.invalidateQueries({ queryKey: ["page", selectedPageId] });
                queryClient.invalidateQueries({ queryKey: ["pages", selectedWsId] });
              }}
              isSaving={updatePageMutation.isPending}
              saveError={saveError}
            />
          ) : (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center text-slate-500">
              <FileText className="mb-3 h-10 w-10 text-slate-700" />
              <p className="text-sm">
                {selectedWsId
                  ? "Select or create a page in this workspace to start editing."
                  : "Create an organization and workspace on the left to get started."}
              </p>
            </div>
          )}
        </div>

        {showAiPanel && (
          <AiAssistantPanel
            workspaceId={selectedWsId}
            organizationId={selectedOrgId}
            pageId={selectedPageId}
            canEdit={canEditPage(activePageQuery.data?.effective_role ?? activeWorkspace?.role)}
            activePageText={activePageQuery.data?.content_text ?? ""}
            onSelectPage={(pid) => setSelectedPageId(pid)}
            onProposalApplied={() => {
              queryClient.invalidateQueries({ queryKey: ["page", selectedPageId] });
              queryClient.invalidateQueries({ queryKey: ["pages", selectedWsId] });
            }}
            onClose={() => setShowAiPanel(false)}
          />
        )}
      </main>
    </div>
  );
}

