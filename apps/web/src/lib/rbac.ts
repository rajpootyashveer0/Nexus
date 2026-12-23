export type WorkspaceRole = "owner" | "editor" | "viewer";

const ROLE_ORDER: Record<WorkspaceRole, number> = {
  viewer: 1,
  editor: 2,
  owner: 3,
};

export function canEditPage(role: WorkspaceRole | null | undefined): boolean {
  if (!role) return false;
  return ROLE_ORDER[role] >= ROLE_ORDER.editor;
}

export function canManageWorkspace(role: WorkspaceRole | null | undefined): boolean {
  if (!role) return false;
  return ROLE_ORDER[role] >= ROLE_ORDER.owner;
}

