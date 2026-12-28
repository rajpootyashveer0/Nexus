"use client";

import Collaboration from "@tiptap/extension-collaboration";
import CollaborationCursor from "@tiptap/extension-collaboration-cursor";
import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, useEditor, type Extensions } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import {
  Bold,
  Code,
  Heading1,
  Heading2,
  History,
  Italic,
  List,
  Lock,
  MessageSquare,
  Save,
  Wifi,
  WifiOff,
} from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { IndexeddbPersistence } from "y-indexeddb";
import { WebsocketProvider } from "y-websocket";
import * as Y from "yjs";
import { api, type PageDocument, type UserProfile } from "@/lib/api";
import { canEditPage } from "@/lib/rbac";
import { CommentsPanel } from "./CommentsPanel";
import { VersionHistoryPanel } from "./VersionHistoryPanel";

const CURSOR_COLORS = ["#818cf8", "#34d399", "#f472b6", "#fbbf24", "#38bdf8", "#a78bfa"];

function pickUserColor(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return CURSOR_COLORS[hash % CURSOR_COLORS.length];
}

interface AwarenessUser {
  name: string;
  color: string;
}

interface PageEditorProps {
  page: PageDocument;
  currentUser: UserProfile;
  onSave: (payload: {
    title: string;
    content_json: Record<string, unknown>;
    content_text: string;
    expected_version: number;
  }) => Promise<void>;
  onVersionRestored: () => void;
  isSaving: boolean;
  saveError: string | null;
}

export function PageEditor({
  page,
  currentUser,
  onSave,
  onVersionRestored,
  isSaving,
  saveError,
}: PageEditorProps) {
  const editable = canEditPage(page.effective_role);
  const [title, setTitle] = useState(page.title);
  const [connectionStatus, setConnectionStatus] = useState<
    "connecting" | "connected" | "disconnected"
  >("connecting");
  const [activePeers, setActivePeers] = useState<AwarenessUser[]>([]);
  const [sidePanel, setSidePanel] = useState<"comments" | "history" | null>(null);
  const [provider, setProvider] = useState<WebsocketProvider | null>(null);

  const ydoc = useMemo(() => new Y.Doc(), []);
  const userColor = useMemo(() => pickUserColor(currentUser.email), [currentUser.email]);

  useEffect(() => {
    setTitle(page.title);
  }, [page.title]);

  useEffect(() => {
    const idb = new IndexeddbPersistence(`nexus-page-${page.id}-e${page.doc_epoch}`, ydoc);
    let cancelled = false;
    let wsProvider: WebsocketProvider | null = null;

    const connect = async () => {
      try {
        const ticketRes = await api.issueCollabTicket(page.id);
        if (cancelled) return;

        wsProvider = new WebsocketProvider(ticketRes.wsUrl, page.id, ydoc, {
          params: { ticket: ticketRes.ticket },
        });
        wsProvider.awareness.setLocalStateField("user", {
          name: currentUser.display_name,
          color: userColor,
        });

        wsProvider.on("status", ({ status }: { status: "connected" | "connecting" | "disconnected" }) => {
          setConnectionStatus(status);
        });

        const refreshPeers = () => {
          if (!wsProvider) return;
          const peers: AwarenessUser[] = [];
          wsProvider.awareness.getStates().forEach((state) => {
            if (state.user && typeof state.user.name === "string") {
              peers.push({
                name: state.user.name,
                color: typeof state.user.color === "string" ? state.user.color : "#818cf8",
              });
            }
          });
          setActivePeers(peers);
        };

        wsProvider.awareness.on("change", refreshPeers);
        refreshPeers();
        setProvider(wsProvider);
      } catch {
        setConnectionStatus("disconnected");
      }
    };

    void connect();

    return () => {
      cancelled = true;
      setProvider(null);
      if (wsProvider) {
        wsProvider.destroy();
      }
      void idb.destroy();
      ydoc.destroy();
    };
  }, [page.id, page.doc_epoch, ydoc, currentUser.display_name, userColor]);

  const extensions = useMemo<Extensions>(() => {
    const base: Extensions = [
      StarterKit.configure({ history: false }),
      Placeholder.configure({
        placeholder: editable
          ? "Start writing your team knowledge..."
          : "Read-only view (viewer role)",
      }),
      Collaboration.configure({ document: ydoc }),
    ];

    if (provider) {
      base.push(
        CollaborationCursor.configure({
          provider,
          user: { name: currentUser.display_name, color: userColor },
        }),
      );
    }

    return base;
  }, [editable, ydoc, provider, currentUser.display_name, userColor]);

  const editor = useEditor(
    {
      extensions,
      editable,
      immediatelyRender: false,
    },
    [extensions, editable],
  );

  useEffect(() => {
    if (editor) {
      editor.setEditable(editable);
    }
  }, [editor, editable]);

  const handleSave = async () => {
    if (!editor || !editable) return;
    await onSave({
      title: title.trim() || "Untitled",
      content_json: editor.getJSON() as Record<string, unknown>,
      content_text: editor.getText(),
      expected_version: page.version,
    });
  };

  return (
    <div className="flex flex-1 overflow-hidden">
      <div className="flex flex-1 flex-col overflow-hidden">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 px-6 py-3">
          <div className="flex items-center gap-3">
            <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-xs font-medium uppercase tracking-wide text-slate-300">
              Role: {page.effective_role ?? "none"}
            </span>
            <span className="text-xs text-slate-500">v{page.version}</span>
            <span
              className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-xs ${
                connectionStatus === "connected"
                  ? "bg-emerald-500/10 text-emerald-300"
                  : connectionStatus === "connecting"
                    ? "bg-slate-800 text-slate-300"
                    : "bg-amber-500/10 text-amber-300"
              }`}
            >
              {connectionStatus === "connected" ? (
                <Wifi className="h-3 w-3" />
              ) : (
                <WifiOff className="h-3 w-3" />
              )}
              {connectionStatus === "connected"
                ? "Live Sync"
                : connectionStatus === "connecting"
                  ? "Connecting..."
                  : "Offline (saved locally)"}
            </span>

            {!editable && (
              <span className="inline-flex items-center gap-1 rounded-md bg-amber-500/10 px-2 py-0.5 text-xs text-amber-300">
                <Lock className="h-3 w-3" /> Read-only access
              </span>
            )}
          </div>

          <div className="flex items-center gap-2">
            {activePeers.length > 0 && (
              <div className="mr-2 flex -space-x-1.5">
                {activePeers.slice(0, 5).map((peer, idx) => (
                  <span
                    key={`${peer.name}-${idx}`}
                    title={peer.name}
                    style={{ backgroundColor: peer.color }}
                    className="flex h-6 w-6 items-center justify-center rounded-full border border-slate-950 text-[10px] font-bold text-slate-950"
                  >
                    {peer.name.slice(0, 1).toUpperCase()}
                  </span>
                ))}
              </div>
            )}

            <button
              type="button"
              onClick={() => setSidePanel((s) => (s === "comments" ? null : "comments"))}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                sidePanel === "comments"
                  ? "border-indigo-500 bg-indigo-600/20 text-indigo-200"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <MessageSquare className="h-3.5 w-3.5" /> Comments
            </button>

            <button
              type="button"
              onClick={() => setSidePanel((s) => (s === "history" ? null : "history"))}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium transition ${
                sidePanel === "history"
                  ? "border-indigo-500 bg-indigo-600/20 text-indigo-200"
                  : "border-slate-700 bg-slate-900 text-slate-300 hover:bg-slate-800"
              }`}
            >
              <History className="h-3.5 w-3.5" /> History
            </button>

            {editable && (
              <button
                type="button"
                onClick={handleSave}
                disabled={isSaving}
                className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-sm font-medium text-white transition hover:bg-indigo-500 disabled:opacity-50"
              >
                <Save className="h-4 w-4" />
                {isSaving ? "Saving..." : "Save"}
              </button>
            )}
          </div>
        </div>

        {saveError && (
          <div className="border-b border-rose-900/60 bg-rose-950/60 px-6 py-2 text-sm text-rose-200">
            {saveError}
          </div>
        )}

        {editable && editor && (
          <div className="flex flex-wrap items-center gap-1 border-b border-slate-800/80 bg-slate-900/50 px-6 py-2">
            <ToolbarButton
              active={editor.isActive("bold")}
              onClick={() => editor.chain().focus().toggleBold().run()}
              label="Bold"
            >
              <Bold className="h-4 w-4" />
            </ToolbarButton>
            <ToolbarButton
              active={editor.isActive("italic")}
              onClick={() => editor.chain().focus().toggleItalic().run()}
              label="Italic"
            >
              <Italic className="h-4 w-4" />
            </ToolbarButton>
            <ToolbarButton
              active={editor.isActive("heading", { level: 1 })}
              onClick={() => editor.chain().focus().toggleHeading({ level: 1 }).run()}
              label="Heading 1"
            >
              <Heading1 className="h-4 w-4" />
            </ToolbarButton>
            <ToolbarButton
              active={editor.isActive("heading", { level: 2 })}
              onClick={() => editor.chain().focus().toggleHeading({ level: 2 }).run()}
              label="Heading 2"
            >
              <Heading2 className="h-4 w-4" />
            </ToolbarButton>
            <ToolbarButton
              active={editor.isActive("bulletList")}
              onClick={() => editor.chain().focus().toggleBulletList().run()}
              label="Bullet List"
            >
              <List className="h-4 w-4" />
            </ToolbarButton>
            <ToolbarButton
              active={editor.isActive("codeBlock")}
              onClick={() => editor.chain().focus().toggleCodeBlock().run()}
              label="Code Block"
            >
              <Code className="h-4 w-4" />
            </ToolbarButton>
          </div>
        )}

        <div className="flex-1 overflow-y-auto px-8 py-6">
          <div className="mx-auto max-w-3xl">
            <input
              type="text"
              value={title}
              disabled={!editable}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Page title"
              className="mb-6 w-full bg-transparent text-3xl font-bold text-slate-50 placeholder-slate-600 focus:outline-none disabled:cursor-not-allowed"
            />
            <div className="tiptap-editor rounded-xl border border-slate-800/80 bg-slate-900/40 p-5 text-slate-200">
              <EditorContent editor={editor} />
            </div>
          </div>
        </div>
      </div>

      {sidePanel === "comments" && (
        <CommentsPanel
          pageId={page.id}
          role={page.effective_role}
          currentUserId={currentUser.id}
          onClose={() => setSidePanel(null)}
        />
      )}

      {sidePanel === "history" && (
        <VersionHistoryPanel
          pageId={page.id}
          role={page.effective_role}
          onRestored={onVersionRestored}
          onClose={() => setSidePanel(null)}
        />
      )}
    </div>
  );
}

function ToolbarButton({
  active,
  onClick,
  label,
  children,
}: {
  active: boolean;
  onClick: () => void;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className={`rounded-md p-1.5 transition ${
        active
          ? "bg-indigo-600/30 text-indigo-300"
          : "text-slate-400 hover:bg-slate-800 hover:text-slate-100"
      }`}
    >
      {children}
    </button>
  );
}
