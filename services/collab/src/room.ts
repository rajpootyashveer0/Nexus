import type { Logger } from "pino";
import * as encoding from "lib0/encoding";
import * as decoding from "lib0/decoding";
import type { WebSocket } from "ws";
import * as awarenessProtocol from "y-protocols/awareness";
import * as syncProtocol from "y-protocols/sync";
import * as Y from "yjs";
import type { SnapshotSaver, WorkspaceRole } from "./auth.js";
import type { PubSubAdapter } from "./pubsub.js";

export const MESSAGE_SYNC = 0;
export const MESSAGE_AWARENESS = 1;

export interface RoomClient {
  ws: WebSocket;
  identity: { subject: string; email: string; displayName: string };
  role: WorkspaceRole;
  awarenessClientIds: Set<number>;
}

export interface RoomOptions {
  pageId: string;
  docEpoch: number;
  initialYjsStateB64: string | null;
  compactionDebounceMs: number;
  compactionUpdateThreshold: number;
  pubsub: PubSubAdapter;
  saveSnapshot: SnapshotSaver;
  logger: Logger;
  onEmpty: (pageId: string) => void;
}

export class CollabRoom {
  readonly pageId: string;
  readonly doc = new Y.Doc();
  readonly awareness = new awarenessProtocol.Awareness(this.doc);
  readonly clients = new Map<WebSocket, RoomClient>();
  docEpoch: number;

  private updatesSinceCompact = 0;
  private lastEditorIdentity: { subject: string; email: string; displayName: string } | null = null;
  private compactTimer: NodeJS.Timeout | null = null;
  private compacting = false;
  private subscribed = false;

  constructor(private readonly opts: RoomOptions) {
    this.pageId = opts.pageId;
    this.docEpoch = opts.docEpoch;

    if (opts.initialYjsStateB64) {
      const initial = Buffer.from(opts.initialYjsStateB64, "base64");
      if (initial.byteLength > 0) {
        Y.applyUpdate(this.doc, new Uint8Array(initial), "snapshot-init");
      }
    }

    this.doc.on("update", (update: Uint8Array, origin: unknown) => {
      if (origin === "snapshot-init") {
        return;
      }

      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.writeUpdate(encoder, update);
      const payload = encoding.toUint8Array(encoder);

      for (const client of this.clients.values()) {
        if (origin !== client && client.ws.readyState === client.ws.OPEN) {
          client.ws.send(payload);
        }
      }

      if (origin !== "pubsub") {
        void this.opts.pubsub.publishDocUpdate(this.pageId, update);
        if (origin && typeof origin === "object" && "identity" in origin) {
          this.lastEditorIdentity = (origin as RoomClient).identity;
        }
        this.updatesSinceCompact += 1;
        this.scheduleCompaction();
      }
    });

    this.awareness.on(
      "update",
      (
        { added, updated, removed }: { added: number[]; updated: number[]; removed: number[] },
        origin: unknown,
      ) => {
        const changedClients = added.concat(updated, removed);
        if (origin && typeof origin === "object" && "awarenessClientIds" in origin) {
          const client = origin as RoomClient;
          for (const id of added.concat(updated)) {
            client.awarenessClientIds.add(id);
          }
          for (const id of removed) {
            client.awarenessClientIds.delete(id);
          }
        }

        const awarenessUpdate = awarenessProtocol.encodeAwarenessUpdate(
          this.awareness,
          changedClients,
        );
        const encoder = encoding.createEncoder();
        encoding.writeVarUint(encoder, MESSAGE_AWARENESS);
        encoding.writeVarUint8Array(encoder, awarenessUpdate);
        const payload = encoding.toUint8Array(encoder);

        for (const client of this.clients.values()) {
          if (client.ws.readyState === client.ws.OPEN) {
            client.ws.send(payload);
          }
        }

        if (origin !== "pubsub") {
          void this.opts.pubsub.publishAwarenessUpdate(this.pageId, awarenessUpdate);
        }
      },
    );
  }

  async init(): Promise<void> {
    if (this.subscribed) return;
    this.subscribed = true;
    await this.opts.pubsub.subscribe(this.pageId, {
      onDocUpdate: (update) => {
        Y.applyUpdate(this.doc, update, "pubsub");
      },
      onAwarenessUpdate: (update) => {
        awarenessProtocol.applyAwarenessUpdate(this.awareness, update, "pubsub");
      },
    });
  }

  addClient(client: RoomClient): void {
    this.clients.set(client.ws, client);

    // Send Sync Step 1
    const syncEncoder = encoding.createEncoder();
    encoding.writeVarUint(syncEncoder, MESSAGE_SYNC);
    syncProtocol.writeSyncStep1(syncEncoder, this.doc);
    client.ws.send(encoding.toUint8Array(syncEncoder));

    // Send current awareness states if any exist
    const awarenessStates = this.awareness.getStates();
    if (awarenessStates.size > 0) {
      const awarenessEncoder = encoding.createEncoder();
      encoding.writeVarUint(awarenessEncoder, MESSAGE_AWARENESS);
      encoding.writeVarUint8Array(
        awarenessEncoder,
        awarenessProtocol.encodeAwarenessUpdate(this.awareness, Array.from(awarenessStates.keys())),
      );
      client.ws.send(encoding.toUint8Array(awarenessEncoder));
    }
  }

  handleMessage(client: RoomClient, raw: Uint8Array): void {
    const decoder = decoding.createDecoder(raw);
    const messageType = decoding.readVarUint(decoder);

    if (messageType === MESSAGE_SYNC) {
      // Peek sync message sub-type (0 = SyncStep1, 1 = SyncStep2, 2 = Update)
      const syncType = decoding.peekVarUint(decoder);
      if (client.role === "viewer" && syncType !== syncProtocol.messageYjsSyncStep1) {
        this.opts.logger.warn(
          { pageId: this.pageId, subject: client.identity.subject, syncType },
          "Dropped write Yjs frame from read-only viewer",
        );
        return;
      }

      const encoder = encoding.createEncoder();
      encoding.writeVarUint(encoder, MESSAGE_SYNC);
      syncProtocol.readSyncMessage(decoder, encoder, this.doc, client);
      if (encoding.length(encoder) > 1 && client.ws.readyState === client.ws.OPEN) {
        client.ws.send(encoding.toUint8Array(encoder));
      }
      return;
    }

    if (messageType === MESSAGE_AWARENESS) {
      const update = decoding.readVarUint8Array(decoder);
      awarenessProtocol.applyAwarenessUpdate(this.awareness, update, client);
    }
  }

  async removeClient(ws: WebSocket): Promise<void> {
    const client = this.clients.get(ws);
    if (!client) return;
    this.clients.delete(ws);

    if (client.awarenessClientIds.size > 0) {
      awarenessProtocol.removeAwarenessStates(
        this.awareness,
        Array.from(client.awarenessClientIds),
        "disconnect",
      );
    }

    if (this.clients.size === 0) {
      await this.compact("disconnect");
      await this.destroy();
      this.opts.onEmpty(this.pageId);
    }
  }

  private scheduleCompaction(): void {
    if (this.updatesSinceCompact >= this.opts.compactionUpdateThreshold) {
      if (this.compactTimer) {
        clearTimeout(this.compactTimer);
        this.compactTimer = null;
      }
      void this.compact("compaction");
      return;
    }

    if (this.compactTimer) {
      clearTimeout(this.compactTimer);
    }
    this.compactTimer = setTimeout(() => {
      this.compactTimer = null;
      void this.compact("compaction");
    }, this.opts.compactionDebounceMs);
  }

  async compact(reason = "compaction"): Promise<void> {
    if (this.compacting || this.updatesSinceCompact === 0 || !this.lastEditorIdentity) {
      return;
    }
    this.compacting = true;
    const identity = this.lastEditorIdentity;
    const snapshot = Y.encodeStateAsUpdate(this.doc);
    const snapshotB64 = Buffer.from(snapshot).toString("base64");
    const pendingCount = this.updatesSinceCompact;

    try {
      const result = await this.opts.saveSnapshot(
        identity,
        this.pageId,
        snapshotB64,
        this.docEpoch,
        reason,
      );
      this.docEpoch = result.docEpoch;
      this.updatesSinceCompact = Math.max(0, this.updatesSinceCompact - pendingCount);
    } catch (err) {
      this.opts.logger.error({ err, pageId: this.pageId }, "Failed to persist compacted snapshot");
    } finally {
      this.compacting = false;
    }
  }

  async resetForEpoch(newEpoch: number, newStateB64: string | null): Promise<void> {
    if (this.compactTimer) {
      clearTimeout(this.compactTimer);
      this.compactTimer = null;
    }
    this.updatesSinceCompact = 0;
    this.docEpoch = newEpoch;

    for (const client of this.clients.values()) {
      if (client.ws.readyState === client.ws.OPEN) {
        client.ws.close(4409, "Document restored to another version");
      }
    }
    this.clients.clear();
    await this.destroy();

    if (newStateB64) {
      const fresh = new Y.Doc();
      Y.applyUpdate(fresh, new Uint8Array(Buffer.from(newStateB64, "base64")), "snapshot-init");
      fresh.destroy();
    }
  }

  async destroy(): Promise<void> {
    if (this.compactTimer) {
      clearTimeout(this.compactTimer);
      this.compactTimer = null;
    }
    if (this.subscribed) {
      this.subscribed = false;
      await this.opts.pubsub.unsubscribe(this.pageId);
    }
    this.awareness.destroy();
    this.doc.destroy();
  }
}
