"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, RotateCcw, X } from "lucide-react";
import { api } from "@/lib/api";
import { canEditPage, type WorkspaceRole } from "@/lib/rbac";

interface VersionHistoryPanelProps {
  pageId: string;
  role: WorkspaceRole | null;
  onRestored: () => void;
  onClose: () => void;
}

export function VersionHistoryPanel({
  pageId,
  role,
  onRestored,
  onClose,
}: VersionHistoryPanelProps) {
  const queryClient = useQueryClient();
  const editable = canEditPage(role);

  const versionsQuery = useQuery({
    queryKey: ["versions", pageId],
    queryFn: () => api.listVersions(pageId),
  });

  const checkpointMutation = useMutation({
    mutationFn: () => api.createVersion(pageId, "manual"),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["versions", pageId] });
    },
  });

  const restoreMutation = useMutation({
    mutationFn: (versionId: string) => api.restoreVersion(pageId, versionId),
    onSuccess: (updatedPage) => {
      queryClient.setQueryData(["page", pageId], updatedPage);
      queryClient.invalidateQueries({ queryKey: ["versions", pageId] });
      onRestored();
    },
  });

  return (
    <aside className="flex w-80 flex-col border-l border-slate-800 bg-slate-900/60">
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <span className="flex items-center gap-2 text-sm font-semibold text-slate-200">
          <History className="h-4 w-4 text-indigo-400" />
          Version History
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      {editable && (
        <div className="border-b border-slate-800 px-4 py-2.5">
          <button
            type="button"
            onClick={() => checkpointMutation.mutate()}
            disabled={checkpointMutation.isPending}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-800 disabled:opacity-50"
          >
            {checkpointMutation.isPending ? "Creating snapshot..." : "Create Checkpoint"}
          </button>
        </div>
      )}

      <div className="flex-1 space-y-2.5 overflow-y-auto p-4">
        {versionsQuery.isLoading && <p className="text-xs text-slate-500">Loading versions...</p>}
        {versionsQuery.data?.map((ver) => (
          <div
            key={ver.id}
            className="rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs"
          >
            <div className="flex items-center justify-between">
              <span className="font-semibold text-slate-200">
                v{ver.version_number} · {ver.snapshot_reason}
              </span>
              {editable && (
                <button
                  type="button"
                  onClick={() => restoreMutation.mutate(ver.id)}
                  disabled={restoreMutation.isPending}
                  className="inline-flex items-center gap-1 rounded-md bg-indigo-600/20 px-2 py-0.5 text-[11px] text-indigo-300 hover:bg-indigo-600/30"
                >
                  <RotateCcw className="h-3 w-3" /> Restore
                </button>
              )}
            </div>
            <p className="mt-1 truncate font-medium text-slate-300">{ver.title}</p>
            <p className="mt-1 text-[11px] text-slate-500">
              {ver.created_by_email} · {new Date(ver.created_at).toLocaleString()}
            </p>
          </div>
        ))}
      </div>
    </aside>
  );
}
