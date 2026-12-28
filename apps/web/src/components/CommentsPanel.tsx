"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, MessageSquare, RotateCcw, Send, Trash2, X } from "lucide-react";
import { useState } from "react";
import { api, type PageComment } from "@/lib/api";
import { canEditPage, canManageWorkspace, type WorkspaceRole } from "@/lib/rbac";

interface CommentsPanelProps {
  pageId: string;
  role: WorkspaceRole | null;
  currentUserId: string;
  onClose: () => void;
}

export function CommentsPanel({ pageId, role, currentUserId, onClose }: CommentsPanelProps) {
  const queryClient = useQueryClient();
  const [body, setBody] = useState("");
  const [replyTo, setReplyTo] = useState<string | null>(null);
  const canComment = canEditPage(role);
  const isOwner = canManageWorkspace(role);

  const commentsQuery = useQuery({
    queryKey: ["comments", pageId],
    queryFn: () => api.listComments(pageId),
  });

  const createMutation = useMutation({
    mutationFn: (payload: { body: string; parent_comment_id?: string | null }) =>
      api.createComment(pageId, payload),
    onSuccess: () => {
      setBody("");
      setReplyTo(null);
      queryClient.invalidateQueries({ queryKey: ["comments", pageId] });
    },
  });

  const resolveMutation = useMutation({
    mutationFn: ({ id, is_resolved }: { id: string; is_resolved: boolean }) =>
      api.updateComment(pageId, id, { is_resolved }),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["comments", pageId] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) => api.deleteComment(pageId, id),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ["comments", pageId] });
    },
  });

  const allComments = commentsQuery.data ?? [];
  const rootComments = allComments.filter((c) => !c.parent_comment_id);
  const repliesByParent = new Map<string, PageComment[]>();
  for (const c of allComments) {
    if (c.parent_comment_id) {
      const list = repliesByParent.get(c.parent_comment_id) ?? [];
      list.push(c);
      repliesByParent.set(c.parent_comment_id, list);
    }
  }

  return (
    <aside className="flex w-80 flex-col border-l border-slate-800 bg-slate-900/60">
      <div className="flex items-center justify-between border-b border-slate-800 px-4 py-3">
        <span className="flex items-center gap-2 text-sm font-semibold text-slate-200">
          <MessageSquare className="h-4 w-4 text-indigo-400" />
          Comments ({allComments.length})
        </span>
        <button
          type="button"
          onClick={onClose}
          className="rounded-md p-1 text-slate-400 hover:bg-slate-800 hover:text-slate-100"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 space-y-3 overflow-y-auto p-4">
        {commentsQuery.isLoading && <p className="text-xs text-slate-500">Loading comments...</p>}
        {!commentsQuery.isLoading && rootComments.length === 0 && (
          <p className="text-xs text-slate-500">
            No comments yet. Mention teammates using <code className="text-slate-300">@email</code>.
          </p>
        )}

        {rootComments.map((comment) => {
          const replies = repliesByParent.get(comment.id) ?? [];
          const canDelete = comment.author_id === currentUserId || isOwner;
          return (
            <div
              key={comment.id}
              className={`rounded-xl border p-3 ${
                comment.is_resolved
                  ? "border-slate-800/70 bg-slate-950/40 opacity-70"
                  : "border-slate-800 bg-slate-950/80"
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <div>
                  <p className="text-xs font-semibold text-slate-200">{comment.author_name}</p>
                  <p className="text-[11px] text-slate-500">
                    {new Date(comment.created_at).toLocaleString()}
                  </p>
                </div>
                <div className="flex items-center gap-1">
                  {canComment && (
                    <button
                      type="button"
                      onClick={() =>
                        resolveMutation.mutate({
                          id: comment.id,
                          is_resolved: !comment.is_resolved,
                        })
                      }
                      title={comment.is_resolved ? "Reopen thread" : "Resolve thread"}
                      className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-emerald-300"
                    >
                      {comment.is_resolved ? (
                        <RotateCcw className="h-3.5 w-3.5" />
                      ) : (
                        <CheckCircle2 className="h-3.5 w-3.5" />
                      )}
                    </button>
                  )}
                  {canDelete && (
                    <button
                      type="button"
                      onClick={() => deleteMutation.mutate(comment.id)}
                      title="Delete comment"
                      className="rounded p-1 text-slate-400 hover:bg-slate-800 hover:text-rose-300"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>
              </div>

              <p className="mt-2 whitespace-pre-wrap text-xs text-slate-300">{comment.body}</p>
              {comment.mentions.length > 0 && (
                <div className="mt-2 flex flex-wrap gap-1">
                  {comment.mentions.map((m) => (
                    <span
                      key={m}
                      className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300"
                    >
                      @{m}
                    </span>
                  ))}
                </div>
              )}

              {replies.length > 0 && (
                <div className="mt-2 space-y-2 border-l border-slate-800 pl-2.5">
                  {replies.map((reply) => (
                    <div key={reply.id} className="text-xs">
                      <span className="font-medium text-slate-300">{reply.author_name}: </span>
                      <span className="text-slate-400">{reply.body}</span>
                    </div>
                  ))}
                </div>
              )}

              {canComment && (
                <button
                  type="button"
                  onClick={() => setReplyTo(replyTo === comment.id ? null : comment.id)}
                  className="mt-2 text-[11px] text-indigo-400 hover:text-indigo-300"
                >
                  {replyTo === comment.id ? "Cancel reply" : "Reply"}
                </button>
              )}
            </div>
          );
        })}
      </div>

      {canComment && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (!body.trim()) return;
            createMutation.mutate({ body: body.trim(), parent_comment_id: replyTo });
          }}
          className="border-t border-slate-800 p-3"
        >
          {replyTo && (
            <div className="mb-1.5 flex items-center justify-between text-[11px] text-indigo-300">
              <span>Replying to thread</span>
              <button type="button" onClick={() => setReplyTo(null)} className="hover:underline">
                Clear
              </button>
            </div>
          )}
          <div className="flex gap-2">
            <input
              type="text"
              value={body}
              onChange={(e) => setBody(e.target.value)}
              placeholder="Write a comment (@mention)..."
              className="flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 text-xs text-slate-100 placeholder-slate-500"
            />
            <button
              type="submit"
              disabled={createMutation.isPending}
              className="rounded-lg bg-indigo-600 px-2.5 py-1.5 text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              <Send className="h-3.5 w-3.5" />
            </button>
          </div>
        </form>
      )}
    </aside>
  );
}
