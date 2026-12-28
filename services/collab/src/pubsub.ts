import { randomUUID } from "node:crypto";
import type { Redis } from "ioredis";

export interface PubSubHandlers {
  onDocUpdate: (update: Uint8Array) => void;
  onAwarenessUpdate: (update: Uint8Array) => void;
}

export interface PubSubAdapter {
  subscribe(pageId: string, handlers: PubSubHandlers): Promise<void>;
  unsubscribe(pageId: string): Promise<void>;
  publishDocUpdate(pageId: string, update: Uint8Array): Promise<void>;
  publishAwarenessUpdate(pageId: string, update: Uint8Array): Promise<void>;
  close(): Promise<void>;
}

interface Envelope {
  origin: string;
  payloadB64: string;
}

export class RedisPubSubAdapter implements PubSubAdapter {
  private readonly instanceId = randomUUID();
  private readonly rooms = new Map<string, PubSubHandlers>();

  constructor(
    private readonly pub: Redis,
    private readonly sub: Redis,
  ) {
    this.sub.on("message", (channel: string, message: string) => {
      try {
        const parsed = JSON.parse(message) as Envelope;
        if (parsed.origin === this.instanceId) {
          return;
        }
        const bytes = new Uint8Array(Buffer.from(parsed.payloadB64, "base64"));
        if (channel.startsWith("nexus:collab:doc:")) {
          const pageId = channel.slice("nexus:collab:doc:".length);
          this.rooms.get(pageId)?.onDocUpdate(bytes);
        } else if (channel.startsWith("nexus:collab:awareness:")) {
          const pageId = channel.slice("nexus:collab:awareness:".length);
          this.rooms.get(pageId)?.onAwarenessUpdate(bytes);
        }
      } catch {
        // Ignore malformed pub/sub frames
      }
    });
  }

  async subscribe(pageId: string, handlers: PubSubHandlers): Promise<void> {
    this.rooms.set(pageId, handlers);
    await this.sub.subscribe(`nexus:collab:doc:${pageId}`, `nexus:collab:awareness:${pageId}`);
  }

  async unsubscribe(pageId: string): Promise<void> {
    this.rooms.delete(pageId);
    await this.sub.unsubscribe(`nexus:collab:doc:${pageId}`, `nexus:collab:awareness:${pageId}`);
  }

  async publishDocUpdate(pageId: string, update: Uint8Array): Promise<void> {
    const payload: Envelope = {
      origin: this.instanceId,
      payloadB64: Buffer.from(update).toString("base64"),
    };
    await this.pub.publish(`nexus:collab:doc:${pageId}`, JSON.stringify(payload));
  }

  async publishAwarenessUpdate(pageId: string, update: Uint8Array): Promise<void> {
    const payload: Envelope = {
      origin: this.instanceId,
      payloadB64: Buffer.from(update).toString("base64"),
    };
    await this.pub.publish(`nexus:collab:awareness:${pageId}`, JSON.stringify(payload));
  }

  async close(): Promise<void> {
    this.rooms.clear();
    this.pub.disconnect();
    this.sub.disconnect();
  }
}

export class InMemoryPubSubAdapter implements PubSubAdapter {
  private readonly rooms = new Map<string, Set<PubSubHandlers>>();

  async subscribe(pageId: string, handlers: PubSubHandlers): Promise<void> {
    let set = this.rooms.get(pageId);
    if (!set) {
      set = new Set();
      this.rooms.set(pageId, set);
    }
    set.add(handlers);
  }

  async unsubscribe(pageId: string): Promise<void> {
    this.rooms.delete(pageId);
  }

  async publishDocUpdate(_pageId: string, _update: Uint8Array): Promise<void> {
    // Single-process room broadcasts directly; pub/sub needed only across replicas
  }

  async publishAwarenessUpdate(_pageId: string, _update: Uint8Array): Promise<void> {
    // Single-process room broadcasts directly
  }

  async close(): Promise<void> {
    this.rooms.clear();
  }
}
