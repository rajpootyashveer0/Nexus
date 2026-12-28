import assert from "node:assert/strict";
import { test } from "node:test";
import * as decoding from "lib0/decoding";
import * as encoding from "lib0/encoding";
import WebSocket from "ws";
import * as awarenessProtocol from "y-protocols/awareness";
import * as syncProtocol from "y-protocols/sync";
import * as Y from "yjs";
import { signCollabTicket, type WorkspaceRole } from "../auth.js";
import { loadConfig } from "../config.js";
import { MESSAGE_AWARENESS, MESSAGE_SYNC } from "../room.js";
import { createCollabServer } from "../server.js";

const TEST_SECRET = "test-collab-hmac-secret";

function delay(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function waitUntil(predicate: () => boolean, timeoutMs = 4000): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  while (!predicate()) {
    if (Date.now() > deadline) {
      throw new Error("Timed out waiting for condition");
    }
    await delay(20);
  }
}

interface TestClientHandle {
  doc: Y.Doc;
  awareness: awarenessProtocol.Awareness;
  ws: WebSocket;
  close(): Promise<void>;
}

async function connectYjsClient(
  port: number,
  pageId: string,
  ticket: string,
  existingDoc?: Y.Doc,
): Promise<TestClientHandle> {
  const doc = existingDoc ?? new Y.Doc();
  const awareness = new awarenessProtocol.Awareness(doc);
  const ws = new WebSocket(`ws://127.0.0.1:${port}/ws/${pageId}?ticket=${encodeURIComponent(ticket)}`);

  const onDocUpdate = (update: Uint8Array, origin: unknown) => {
    if (origin === "remote" || ws.readyState !== WebSocket.OPEN) return;
    const encoder = encoding.createEncoder();
    encoding.writeVarUint(encoder, MESSAGE_SYNC);
    syncProtocol.writeUpdate(encoder, update);
    ws.send(encoding.toUint8Array(encoder));
  };

  const onAwarenessUpdate = (
    { added, updated, removed }: { added: number[]; updated: number[]; removed: number[] },
    origin: unknown,
  ) => {
    if (origin === "remote" || ws.readyState !== WebSocket.OPEN) return;
    const changed = added.concat(updated, removed);
    const encoder = encoding.createEncoder();
    encoding.writeVarUint(encoder, MESSAGE_AWARENESS);
    encoding.writeVarUint8Array(
      encoder,
      awarenessProtocol.encodeAwarenessUpdate(awareness, changed),
    );
    ws.send(encoding.toUint8Array(encoder));
  };

  doc.on("update", onDocUpdate);
  awareness.on("update", onAwarenessUpdate);

  ws.on("message", (data: Buffer) => {
    const decoder = decoding.createDecoder(new Uint8Array(data));
    const msgType = decoding.readVarUint(decoder);
    if (msgType === MESSAGE_SYNC) {
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.readSyncMessage(decoder, encoder, doc, "remote");
      if (encoding.length(encoder) > 1 && ws.readyState === WebSocket.OPEN) {
        ws.send(encoding.toUint8Array(encoder));
      }
    } else if (msgType === MESSAGE_AWARENESS) {
      awarenessProtocol.applyAwarenessUpdate(awareness, decoding.readVarUint8Array(decoder), "remote");
    }
  });

  await new Promise<void>((resolve, reject) => {
    ws.once("open", () => {
      // Initiate client SyncStep1 so server receives client's offline state diff too
      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeSyncStep1(encoder, doc);
      ws.send(encoding.toUint8Array(encoder));
      resolve();
    });
    ws.once("error", reject);
  });

  return {
    doc,
    awareness,
    ws,
    close: async () => {
      doc.off("update", onDocUpdate);
      awareness.off("update", onAwarenessUpdate);
      awareness.destroy();
      if (ws.readyState === WebSocket.OPEN) {
        await new Promise<void>((resolve) => {
          ws.once("close", () => resolve());
          ws.close();
        });
      }
    },
  };
}

test("many simultaneous editors stay consistent and share awareness presence", async () => {
  const snapshots: string[] = [];
  const roles = new Map<string, WorkspaceRole>([
    ["u1", "owner"],
    ["u2", "editor"],
    ["u3", "editor"],
  ]);

  const server = createCollabServer({
    config: {
      ...loadConfig({ INTERNAL_AUTH_SECRET: TEST_SECRET, OTEL_ENABLED: "false" }),
      port: 0,
      compactionDebounceMs: 100,
      compactionUpdateThreshold: 50,
    },
    loadPageContext: async (id, pageId) => ({
      pageId,
      role: roles.get(id.subject) ?? "viewer",
      docEpoch: 1,
      yjsStateB64: null,
    }),
    saveSnapshot: async (_id, _pageId, b64) => {
      snapshots.push(b64);
      return { docEpoch: 1 };
    },
  });

  const port = await server.listen();
  try {
    const t1 = signCollabTicket(TEST_SECRET, {
      subject: "u1",
      email: "u1@acme.test",
      displayName: "Alice",
      pageId: "page-1",
    });
    const t2 = signCollabTicket(TEST_SECRET, {
      subject: "u2",
      email: "u2@acme.test",
      displayName: "Bob",
      pageId: "page-1",
    });
    const t3 = signCollabTicket(TEST_SECRET, {
      subject: "u3",
      email: "u3@acme.test",
      displayName: "Carol",
      pageId: "page-1",
    });

    const c1 = await connectYjsClient(port, "page-1", t1);
    const c2 = await connectYjsClient(port, "page-1", t2);
    const c3 = await connectYjsClient(port, "page-1", t3);

    c1.awareness.setLocalStateField("user", { name: "Alice", color: "#6366f1" });
    c2.awareness.setLocalStateField("user", { name: "Bob", color: "#10b981" });

    // Concurrent edits from all 3 editors
    const arr1 = c1.doc.getArray<string>("blocks");
    const arr2 = c2.doc.getArray<string>("blocks");
    const arr3 = c3.doc.getArray<string>("blocks");
    arr1.push(["[Alice]"]);
    arr2.push(["[Bob]"]);
    arr3.push(["[Carol]"]);

    await waitUntil(() => {
      const len1 = c1.doc.getArray("blocks").length;
      const len2 = c2.doc.getArray("blocks").length;
      const len3 = c3.doc.getArray("blocks").length;
      return len1 === 3 && len2 === 3 && len3 === 3;
    });

    assert.deepEqual(arr1.toArray(), arr2.toArray());
    assert.deepEqual(arr2.toArray(), arr3.toArray());
    await waitUntil(() => c3.awareness.getStates().size >= 2);

    await c1.close();
    await c2.close();
    await c3.close();
    await waitUntil(() => snapshots.length >= 1);
  } finally {
    await server.close();
  }
});

test("offline edits merge cleanly on reconnect and compacted snapshot reloads", async () => {
  let latestSnapshot: string | null = null;
  const server = createCollabServer({
    config: {
      ...loadConfig({ INTERNAL_AUTH_SECRET: TEST_SECRET, OTEL_ENABLED: "false" }),
      port: 0,
      compactionDebounceMs: 60,
      compactionUpdateThreshold: 50,
    },
    loadPageContext: async (_id, pageId) => ({
      pageId,
      role: "editor",
      docEpoch: 1,
      yjsStateB64: latestSnapshot,
    }),
    saveSnapshot: async (_id, _pageId, b64) => {
      latestSnapshot = b64;
      return { docEpoch: 1 };
    },
  });

  const port = await server.listen();
  try {
    const ticketA = () =>
      signCollabTicket(TEST_SECRET, {
        subject: "uA",
        email: "a@acme.test",
        displayName: "A",
        pageId: "page-offline",
      });
    const ticketB = () =>
      signCollabTicket(TEST_SECRET, {
        subject: "uB",
        email: "b@acme.test",
        displayName: "B",
        pageId: "page-offline",
      });

    const clientA = await connectYjsClient(port, "page-offline", ticketA());
    const clientB = await connectYjsClient(port, "page-offline", ticketB());

    clientA.doc.getMap("meta").set("base", "hello");
    await waitUntil(() => clientB.doc.getMap("meta").get("base") === "hello");

    // Client B goes offline
    const offlineDocB = clientB.doc;
    await clientB.close();

    // Both diverge while offline
    clientA.doc.getMap("meta").set("onlineKey", "from-A");
    offlineDocB.getMap("meta").set("offlineKey", "from-B");

    // Client B reconnects with same local Y.Doc (as IndexedDB persistence does)
    const reconnectedB = await connectYjsClient(port, "page-offline", ticketB(), offlineDocB);

    await waitUntil(
      () =>
        clientA.doc.getMap("meta").get("offlineKey") === "from-B" &&
        reconnectedB.doc.getMap("meta").get("onlineKey") === "from-A",
    );

    assert.equal(clientA.doc.getMap("meta").get("base"), "hello");
    assert.equal(reconnectedB.doc.getMap("meta").get("base"), "hello");

    await clientA.close();
    await reconnectedB.close();

    await waitUntil(() => latestSnapshot !== null);

    // Connect a brand-new client -> loads compacted snapshot from Core API mock
    const clientC = await connectYjsClient(port, "page-offline", ticketA());
    await waitUntil(() => clientC.doc.getMap("meta").get("offlineKey") === "from-B");
    assert.equal(clientC.doc.getMap("meta").get("onlineKey"), "from-A");
    await clientC.close();
  } finally {
    await server.close();
  }
});

test("read-only viewer cannot mutate room Y.Doc and mismatched ticket is rejected", async () => {
  const server = createCollabServer({
    config: {
      ...loadConfig({ INTERNAL_AUTH_SECRET: TEST_SECRET, OTEL_ENABLED: "false" }),
      port: 0,
    },
    loadPageContext: async (id, pageId) => ({
      pageId,
      role: id.subject === "viewer" ? "viewer" : "editor",
      docEpoch: 1,
      yjsStateB64: null,
    }),
    saveSnapshot: async () => ({ docEpoch: 1 }),
  });

  const port = await server.listen();
  try {
    const editorTicket = signCollabTicket(TEST_SECRET, {
      subject: "editor",
      email: "e@acme.test",
      displayName: "Editor",
      pageId: "page-rbac",
    });
    const viewerTicket = signCollabTicket(TEST_SECRET, {
      subject: "viewer",
      email: "v@acme.test",
      displayName: "Viewer",
      pageId: "page-rbac",
    });

    const editor = await connectYjsClient(port, "page-rbac", editorTicket);
    const viewer = await connectYjsClient(port, "page-rbac", viewerTicket);

    editor.doc.getText("body").insert(0, "Trusted content");
    await waitUntil(() => viewer.doc.getText("body").toString() === "Trusted content");

    // Viewer attempts a local mutation (simulating forged client write over WS)
    viewer.doc.getText("body").insert(0, "HACKED ");
    await delay(100);

    // Server & editor must NOT accept viewer's write
    assert.equal(editor.doc.getText("body").toString(), "Trusted content");

    // Ticket minted for page-rbac cannot open page-other
    await assert.rejects(
      () =>
        new Promise<void>((resolve, reject) => {
          const badWs = new WebSocket(
            `ws://127.0.0.1:${port}/ws/page-other?ticket=${encodeURIComponent(editorTicket)}`,
          );
          badWs.once("open", () => {
            badWs.close();
            resolve();
          });
          badWs.once("error", reject);
        }),
    );

    await editor.close();
    await viewer.close();
  } finally {
    await server.close();
  }
});
