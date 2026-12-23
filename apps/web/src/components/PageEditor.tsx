"use client";

import Placeholder from "@tiptap/extension-placeholder";
import { EditorContent, useEditor } from "@tiptap/react";
import StarterKit from "@tiptap/starter-kit";
import { Bold, Code, Heading1, Heading2, Italic, List, Lock, Save } from "lucide-react";
import { useEffect, useState } from "react";
import type { PageDocument } from "@/lib/api";
import { canEditPage } from "@/lib/rbac";

interface PageEditorProps {
  page: PageDocument;
  onSave: (payload: {
    title: string;
    content_json: Record<string, unknown>;
    content_text: string;
    expected_version: number;
  }) => Promise<void>;
  isSaving: boolean;
  saveError: string | null;
}

export function PageEditor({ page, onSave, isSaving, saveError }: PageEditorProps) {
  const editable = canEditPage(page.effective_role);
  const [title, setTitle] = useState(page.title);

  const editor = useEditor({
    extensions: [
      StarterKit,
      Placeholder.configure({
        placeholder: editable
          ? "Start writing your team knowledge..."
          : "Read-only view (viewer role)",
      }),
    ],
    content: page.content_json,
    editable,
    immediatelyRender: false,
  });

  useEffect(() => {
    setTitle(page.title);
    if (editor) {
      editor.setEditable(editable);
      editor.commands.setContent(page.content_json, false);
    }
  }, [page.id, page.version, page.title, page.content_json, editable, editor]);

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
    <div className="flex flex-1 flex-col overflow-hidden">
      <div className="flex items-center justify-between border-b border-slate-800 px-6 py-3">
        <div className="flex items-center gap-3">
          <span className="rounded-full border border-slate-700 bg-slate-900 px-2.5 py-0.5 text-xs font-medium uppercase tracking-wide text-slate-300">
            Role: {page.effective_role ?? "none"}
          </span>
          <span className="text-xs text-slate-500">v{page.version}</span>
          {!editable && (
            <span className="inline-flex items-center gap-1 rounded-md bg-amber-500/10 px-2 py-0.5 text-xs text-amber-300">
              <Lock className="h-3 w-3" /> Read-only access
            </span>
          )}
        </div>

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

