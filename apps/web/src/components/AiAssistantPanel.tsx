"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, Check, FileText, Search, Send, Sparkles, Wand2, X } from "lucide-react";
import { useState } from "react";
import { api, type ChatResponse, type SearchResponse } from "@/lib/api";

interface AiAssistantPanelProps {
  workspaceId: string | null;
  organizationId: string | null;
  pageId: string | null;
  canEdit: boolean;
  activePageText: string;
  onSelectPage: (pageId: string) => void;
  onProposalApplied: () => void;
  onClose: () => void;
}

export function AiAssistantPanel({
  workspaceId,
  organizationId,
  pageId,
  canEdit,
  activePageText,
  onSelectPage,
  onProposalApplied,
  onClose,
}: AiAssistantPanelProps) {
  const queryClient = useQueryClient();
  const [tab, setTab] = useState<"chat" | "search" | "agent">("chat");
  const [input, setInput] = useState("");
  const [chatResult, setChatResult] = useState<ChatResponse | null>(null);
  const [searchResult, setSearchResult] = useState<SearchResponse | null>(null);
  const [summaryText, setSummaryText] = useState<string | null>(null);

  const proposalsQuery = useQuery({
    queryKey: ["proposals", pageId],
    queryFn: () => api.listProposals(pageId!),
    enabled: Boolean(pageId) && tab === "agent",
  });

  const chatMutation = useMutation({
    mutationFn: (question: string) =>
      api.aiChat({ question, top_k: 5, workspace_id: workspaceId }),
    onSuccess: (data) => {
      setChatResult(data);
    },
  });

  const searchMutation = useMutation({
    mutationFn: (query: string) =>
      api.aiSearch({ query, top_k: 8, workspace_id: workspaceId }),
    onSuccess: (data) => {
      setSearchResult(data);
    },
  });

  const summarizeMutation = useMutation({
    mutationFn: (text: string) => api.aiSummarize(text),
    onSuccess: (data) => {
      setSummaryText(data.result);
    },
  });

  const proposeMutation = useMutation({
    mutationFn: (instruction: string) =>
      api.agentPropose({
        page_id: pageId!,
        instruction,
        organization_id: organizationId,
      }),
    onSuccess: () => {
      setInput("");
      queryClient.invalidateQueries({ queryKey: ["proposals", pageId] });
      if (organizationId) {
        queryClient.invalidateQueries({ queryKey: ["ai-usage", organizationId] });
      }
    },
  });

  const approveMutation = useMutation({
    mutationFn: (proposalId: string) => api.approveProposal(pageId!, proposalId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proposals", pageId] });
      onProposalApplied();
    },
  });

  const rejectMutation = useMutation({
    mutationFn: (proposalId: string) => api.rejectProposal(pageId!, proposalId),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["proposals", pageId] });
    },
  });

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    if (!input.trim()) return;
    if (tab === "chat") {
      chatMutation.mutate(input.trim());
    } else if (tab === "search") {
      searchMutation.mutate(input.trim());
    } else if (tab === "agent" && pageId && canEdit) {
      proposeMutation.mutate(input.trim());
    }
  };

  return (
    <aside className="flex w-96 flex-col border-l border-slate-800 bg-slate-900/70">
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <span className="flex items-center gap-2 text-sm font-semibold text-slate-200">
          <Bot className="h-4 w-4 text-indigo-400" />
          Knowledge & AI
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex items-center gap-2 border-b border-slate-800 px-4 py-2">
        <button
          type="button"
          onClick={() => setTab("chat")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium ${
            tab === "chat"
              ? "bg-indigo-600/20 text-indigo-200"
              : "text-slate-400 hover:bg-slate-800"
          }`}
        >
          <Sparkles className="h-3.5 w-3.5" /> Ask AI
        </button>
        <button
          type="button"
          onClick={() => setTab("search")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium ${
            tab === "search"
              ? "bg-indigo-600/20 text-indigo-200"
              : "text-slate-400 hover:bg-slate-800"
          }`}
        >
          <Search className="h-3.5 w-3.5" /> Search
        </button>
        <button
          type="button"
          onClick={() => setTab("agent")}
          className={`inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1 text-xs font-medium ${
            tab === "agent"
              ? "bg-indigo-600/20 text-indigo-200"
              : "text-slate-400 hover:bg-slate-800"
          }`}
        >
          <Wand2 className="h-3.5 w-3.5" /> Agent
        </button>

        {activePageText.trim().length > 0 && (
          <button
            type="button"
            onClick={() => summarizeMutation.mutate(activePageText)}
            disabled={summarizeMutation.isPending}
            className="ml-auto rounded-lg border border-slate-700 bg-slate-950 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-800"
          >
            {summarizeMutation.isPending ? "..." : "Summarize Page"}
          </button>
        )}
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4 text-xs">
        {summaryText && (
          <div className="rounded-xl border border-indigo-500/30 bg-indigo-950/30 p-3 text-slate-200">
            <p className="mb-1 font-semibold text-indigo-300">Page Summary</p>
            <p className="whitespace-pre-wrap text-slate-300">{summaryText}</p>
          </div>
        )}

        {tab === "chat" && chatResult && (
          <div className="space-y-3">
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-3">
              <p className="whitespace-pre-wrap leading-relaxed text-slate-200">
                {chatResult.answer}
              </p>
              <p className="mt-2 text-[10px] text-slate-500">Model: {chatResult.model}</p>
            </div>

            {chatResult.citations.length > 0 && (
              <div className="space-y-1.5">
                <p className="font-semibold uppercase tracking-wider text-[10px] text-slate-400">
                  Citations
                </p>
                {chatResult.citations.map((c) => (
                  <button
                    key={`${c.page_id}-${c.index}`}
                    type="button"
                    onClick={() => onSelectPage(c.page_id)}
                    className="block w-full rounded-lg border border-slate-800 bg-slate-950/60 p-2.5 text-left transition hover:border-indigo-500/50"
                  >
                    <p className="flex items-center gap-1.5 font-semibold text-indigo-300">
                      <FileText className="h-3 w-3" /> [{c.index}] {c.page_title}
                    </p>
                    <p className="mt-1 line-clamp-2 text-[11px] text-slate-400">{c.snippet}</p>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === "search" && searchResult && (
          <div className="space-y-2">
            {searchResult.results.length === 0 && (
              <p className="text-slate-500">No accessible chunks matched your query.</p>
            )}
            {searchResult.results.map((hit) => (
              <button
                key={hit.chunk_id}
                type="button"
                onClick={() => onSelectPage(hit.page_id)}
                className="block w-full rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-left transition hover:border-indigo-500/50"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-slate-200">{hit.page_title}</span>
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-400">
                    {hit.score.toFixed(3)}
                  </span>
                </div>
                {hit.heading && (
                  <p className="mt-0.5 text-[10px] text-indigo-300">{hit.heading}</p>
                )}
                <p className="mt-1 line-clamp-3 text-[11px] text-slate-400">{hit.snippet}</p>
              </button>
            ))}
          </div>
        )}

        {tab === "agent" && (
          <div className="space-y-3">
            {!pageId ? (
              <p className="text-slate-500">Select a page to propose and review AI agent edits.</p>
            ) : !canEdit ? (
              <p className="rounded-lg border border-slate-800 bg-slate-950 p-2.5 text-slate-400">
                Editor permissions are required to propose or approve agent edits on this page.
              </p>
            ) : (
              <p className="text-[11px] text-slate-400">
                Proposals never modify the document until explicitly approved below.
              </p>
            )}

            {proposalsQuery.data && proposalsQuery.data.length === 0 && (
              <p className="text-slate-500">No edit proposals yet for this page.</p>
            )}

            {proposalsQuery.data?.map((proposal) => (
              <div
                key={proposal.id}
                className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/80 p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-semibold text-slate-200">{proposal.instruction}</span>
                  <span
                    className={`rounded px-1.5 py-0.5 text-[10px] font-medium uppercase ${
                      proposal.status === "applied"
                        ? "bg-emerald-500/20 text-emerald-300"
                        : proposal.status === "rejected"
                          ? "bg-rose-500/20 text-rose-300"
                          : "bg-amber-500/20 text-amber-300"
                    }`}
                  >
                    {proposal.status}
                  </span>
                </div>
                {proposal.rationale && (
                  <p className="text-[11px] text-slate-400">{proposal.rationale}</p>
                )}
                <pre className="max-h-36 overflow-y-auto whitespace-pre-wrap rounded-lg border border-slate-800 bg-slate-900 p-2 text-[11px] text-slate-300">
                  {proposal.proposed_content_text}
                </pre>
                <div className="flex items-center justify-between text-[10px] text-slate-500">
                  <span>
                    {proposal.model} · {proposal.prompt_version}
                  </span>
                  <span>v{proposal.base_version}</span>
                </div>
                {proposal.status === "pending" && canEdit && (
                  <div className="flex gap-2 pt-1">
                    <button
                      type="button"
                      onClick={() => approveMutation.mutate(proposal.id)}
                      disabled={approveMutation.isPending || rejectMutation.isPending}
                      className="inline-flex flex-1 items-center justify-center gap-1 rounded-lg bg-emerald-600 px-2.5 py-1.5 text-xs font-medium text-white hover:bg-emerald-500 disabled:opacity-50"
                    >
                      <Check className="h-3.5 w-3.5" /> Approve & Apply
                    </button>
                    <button
                      type="button"
                      onClick={() => rejectMutation.mutate(proposal.id)}
                      disabled={approveMutation.isPending || rejectMutation.isPending}
                      className="inline-flex items-center justify-center gap-1 rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-slate-300 hover:bg-slate-800 disabled:opacity-50"
                    >
                      Reject
                    </button>
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {(chatMutation.isError ||
          searchMutation.isError ||
          proposeMutation.isError ||
          approveMutation.isError ||
          rejectMutation.isError) && (
          <p className="rounded-lg border border-rose-900/50 bg-rose-950/40 p-2 text-rose-200">
            {(
              chatMutation.error ||
              searchMutation.error ||
              proposeMutation.error ||
              approveMutation.error ||
              rejectMutation.error
            )?.message ?? "AI request failed"}
          </p>
        )}
      </div>

      <form onSubmit={handleSubmit} className="border-t border-slate-800 p-3">
        <div className="flex gap-2">
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={tab === "agent" && (!pageId || !canEdit)}
            placeholder={
              tab === "chat"
                ? "Ask a question over your docs..."
                : tab === "search"
                  ? "Search keywords or concepts..."
                  : "Propose a page edit instruction..."
            }
            className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500 disabled:opacity-50"
          />
          <button
            type="submit"
            disabled={
              chatMutation.isPending ||
              searchMutation.isPending ||
              proposeMutation.isPending ||
              (tab === "agent" && (!pageId || !canEdit))
            }
            className="rounded-lg bg-indigo-600 px-2.5 py-1.5 text-white hover:bg-indigo-500 disabled:opacity-50"
          >
            <Send className="h-3.5 w-3.5" />
          </button>
        </div>
      </form>
    </aside>
  );
}
