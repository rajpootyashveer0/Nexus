import { createServer, type IncomingMessage, type Server, type ServerResponse } from "node:http";
import { URL } from "node:url";
import { trace } from "@opentelemetry/api";
import pino, { type Logger } from "pino";
import { WebSocketServer, type WebSocket } from "ws";
import {
  createHttpPageContextLoader,
  createHttpSnapshotSaver,
  verifyCollabTicket,
  type PageContextLoader,
  type SnapshotSaver,
} from "./auth.js";
import type { CollabConfig } from "./config.js";
import { InMemoryPubSubAdapter, type PubSubAdapter } from "./pubsub.js";
import { CollabRoom, type RoomClient } from "./room.js";

export interface CollabServerDeps {
  config: CollabConfig;
  pubsub?: PubSubAdapter;
  loadPageContext?: PageContextLoader;
  saveSnapshot?: SnapshotSaver;
  logger?: Logger;
}

export interface CollabServerHandle {
  httpServer: Server;
  wss: WebSocketServer;
  rooms: Map<string, CollabRoom>;
  listen(): Promise<number>;
  close(): Promise<void>;
}

const tracer = trace.getTracer("nexus-collab");

export function createCollabServer(deps: CollabServerDeps): CollabServerHandle {
  const { config } = deps;
  const logger =
    deps.logger ??
    pino({
      level: config.logLevel,
      base: { service: config.serviceName },
    });

  const pubsub = deps.pubsub ?? new InMemoryPubSubAdapter();
  const internalSecret = config.internalAuthSecret ?? "";
  const loadPageContext =
    deps.loadPageContext ?? createHttpPageContextLoader(config.coreApiUrl, internalSecret);
  const saveSnapshot =
    deps.saveSnapshot ?? createHttpSnapshotSaver(config.coreApiUrl, internalSecret);

  const rooms = new Map<string, CollabRoom>();

  const httpServer = createServer((req: IncomingMessage, res: ServerResponse) => {
    const reqUrl = new URL(req.url ?? "/", "http://localhost");
    if (reqUrl.pathname === "/healthz") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "ok", rooms: rooms.size }));
      return;
    }
    if (reqUrl.pathname === "/readyz") {
      res.writeHead(200, { "Content-Type": "application/json" });
      res.end(JSON.stringify({ status: "ready" }));
      return;
    }
    res.writeHead(404, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ detail: "Not found" }));
  });

  const wss = new WebSocketServer({ noServer: true });

  httpServer.on("upgrade", (req, socket, head) => {
    void tracer.startActiveSpan("collab.ws.upgrade", async (span) => {
      try {
        const reqUrl = new URL(req.url ?? "/", "http://localhost");
        // Expected path: /ws/<pageId>?ticket=<ticket>
        const match = /^\/ws\/([A-Za-z0-9-]+)$/.exec(reqUrl.pathname);
        if (!match) {
          socket.write("HTTP/1.1 404 Not Found\r\n\r\n");
          socket.destroy();
          return;
        }

        const pageId = match[1];
        const ticket = reqUrl.searchParams.get("ticket");
        if (!ticket || !config.internalAuthSecret) {
          socket.write("HTTP/1.1 401 Unauthorized\r\n\r\n");
          socket.destroy();
          return;
        }

        let claims;
        try {
          claims = verifyCollabTicket(config.internalAuthSecret, ticket, pageId);
        } catch (err) {
          logger.warn({ err, pageId }, "Invalid collab ticket");
          socket.write("HTTP/1.1 401 Unauthorized\r\n\r\n");
          socket.destroy();
          return;
        }

        let pageCtx;
        try {
          pageCtx = await loadPageContext(
            {
              subject: claims.subject,
              email: claims.email,
              displayName: claims.displayName,
            },
            pageId,
          );
        } catch (err) {
          const status = (err as Error & { statusCode?: number }).statusCode ?? 403;
          logger.warn({ err, pageId, subject: claims.subject }, "Page access denied");
          socket.write(`HTTP/1.1 ${status === 404 ? "404 Not Found" : "403 Forbidden"}\r\n\r\n`);
          socket.destroy();
          return;
        }

        wss.handleUpgrade(req, socket, head, (ws: WebSocket) => {
          void (async () => {
            let room = rooms.get(pageId);
            if (room && room.docEpoch !== pageCtx.docEpoch) {
              await room.resetForEpoch(pageCtx.docEpoch, pageCtx.yjsStateB64);
              rooms.delete(pageId);
              room = undefined;
            }
            if (!room) {
              room = new CollabRoom({
                pageId,
                docEpoch: pageCtx.docEpoch,
                initialYjsStateB64: pageCtx.yjsStateB64,
                compactionDebounceMs: config.compactionDebounceMs,
                compactionUpdateThreshold: config.compactionUpdateThreshold,
                pubsub,
                saveSnapshot,
                logger,
                onEmpty: (id) => {
                  rooms.delete(id);
                },
              });
              await room.init();
              rooms.set(pageId, room);
            }

            const client: RoomClient = {
              ws,
              identity: {
                subject: claims.subject,
                email: claims.email,
                displayName: claims.displayName,
              },
              role: pageCtx.role,
              awarenessClientIds: new Set(),
            };

            room.addClient(client);
            logger.info(
              { pageId, subject: client.identity.subject, role: client.role },
              "Client joined collab room",
            );

            ws.on("message", (data: Buffer | ArrayBuffer | Buffer[]) => {
              const bytes = Array.isArray(data)
                ? new Uint8Array(Buffer.concat(data))
                : data instanceof ArrayBuffer
                  ? new Uint8Array(data)
                  : new Uint8Array(data);
              room?.handleMessage(client, bytes);
            });

            ws.on("close", () => {
              void room?.removeClient(ws);
            });
          })();
        });
      } finally {
        span.end();
      }
    });
  });

  return {
    httpServer,
    wss,
    rooms,
    listen: () =>
      new Promise<number>((resolve) => {
        httpServer.listen(config.port, config.host, () => {
          const addr = httpServer.address();
          resolve(typeof addr === "object" && addr ? addr.port : config.port);
        });
      }),
    close: async () => {
      for (const room of rooms.values()) {
        await room.compact("shutdown");
        await room.destroy();
      }
      rooms.clear();
      wss.close();
      await pubsub.close();
      await new Promise<void>((resolve, reject) => {
        httpServer.close((err) => (err ? reject(err) : resolve()));
      });
    },
  };
}
