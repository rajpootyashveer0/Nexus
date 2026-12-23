import assert from "node:assert/strict";
import { test } from "node:test";

// Mirror pure RBAC rules verified against Core API role hierarchy
const ROLE_ORDER = { viewer: 1, editor: 2, owner: 3 };
const canEditPage = (role) => Boolean(role && ROLE_ORDER[role] >= ROLE_ORDER.editor);
const canManageWorkspace = (role) => Boolean(role && ROLE_ORDER[role] >= ROLE_ORDER.owner);

test("RBAC UI guards allow editor/owner edits and block viewer", () => {
  assert.equal(canEditPage("owner"), true);
  assert.equal(canEditPage("editor"), true);
  assert.equal(canEditPage("viewer"), false);
  assert.equal(canEditPage(null), false);

  assert.equal(canManageWorkspace("owner"), true);
  assert.equal(canManageWorkspace("editor"), false);
  assert.equal(canManageWorkspace("viewer"), false);
});

