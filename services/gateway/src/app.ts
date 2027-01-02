import cors from "@fastify/cors";
import { context, propagation, trace } from "@opentelemetry/api";
import Fastify, { type FastifyInstance, type FastifyReply, type FastifyRequest } from "fastify";
import {
  createOidcTokenVerifier,
  signCollabTicket,
  signIdentityHeaders,
  type TokenVerifier,
} from "./auth.js";
import type { GatewayConfig } from "./config.js";
import { InMemoryRateLimiter, type RateLimiter } from "./rateLimit.js";

export interface AppDependencies {
  config: GatewayConfig;
  verifyToken?: TokenVerifier;
  rateLimiter?: RateLimiter;
  fetchImpl?: typeof fetch;
}

const tracer = trace.getTracer("nexus-gateway");

export async function buildApp(deps: AppDependencies): Promise<FastifyInstance> {
  const {
    config,
    verifyToken = createOidcTokenVerifier(config),
    rateLimiter = new InMemoryRateLimiter(),
    fetchImpl = fetch,
  } = deps;

  const app = Fastify({
    logger: {
      level: config.logLevel,
      base: { service: config.serviceName },
    },
  });

  await app.register(cors, {
    origin: config.corsOrigin.split(",").map((s) => s.trim()),
    credentials: true,
  });

  app.get("/healthz", async () => ({ status: "ok" }));

  app.get("/metrics", async (_request, reply) => {
    const body =
      "# HELP nexus_service_up Whether nexus-gateway is serving traffic.\n" +
      "# TYPE nexus_service_up gauge\n" +
      'nexus_service_up{service="nexus-gateway"} 1\n';
    return reply.header("content-type", "text/plain; version=0.0.4").send(body);
  });

  app.get("/readyz", async (_request, reply) => {
    try {
      const res = await fetchImpl(`${config.coreApiUrl}/healthz`);
      if (!res.ok) {
        return reply.code(503).send({ status: "degraded", upstream: "core-api" });
      }
      return { status: "ready" };
    } catch {
      return reply.code(503).send({ status: "degraded", upstream: "core-api" });
    }
  });

  app.post("/api/v1/collab/tickets", async (request: FastifyRequest, reply: FastifyReply) => {
    const authHeader = request.headers.authorization;
    if (!authHeader || !authHeader.toLowerCase().startsWith("bearer ")) {
      return reply.code(401).send({ detail: "Missing bearer token" });
    }

    let identity;
    try {
      identity = await verifyToken(authHeader.slice(7).trim());
    } catch (err) {
      request.log.warn({ err }, "JWT validation failed for collab ticket");
      return reply.code(401).send({ detail: "Invalid or expired bearer token" });
    }

    const body = (request.body ?? {}) as { pageId?: unknown };
    if (typeof body.pageId !== "string" || !body.pageId) {
      return reply.code(400).send({ detail: "Missing pageId" });
    }
    if (!config.internalAuthSecret) {
      return reply.code(503).send({ detail: "Collab signing secret not configured" });
    }

    const headers: Record<string, string> = {
      authorization: authHeader,
      ...signIdentityHeaders(config.internalAuthSecret, identity),
    };
    const pageRes = await fetchImpl(
      `${config.coreApiUrl}/api/v1/pages/${encodeURIComponent(body.pageId)}`,
      { method: "GET", headers },
    );
    if (!pageRes.ok) {
      const errBody = await pageRes.text();
      return reply
        .code(pageRes.status)
        .header("content-type", pageRes.headers.get("content-type") ?? "application/json")
        .send(errBody);
    }

    const pageData = (await pageRes.json()) as {
      effective_role: string | null;
      doc_epoch?: number;
    };
    const ticket = signCollabTicket(config.internalAuthSecret, {
      ...identity,
      pageId: body.pageId,
    });
    return {
      ticket,
      wsUrl: config.collabPublicWsUrl,
      role: pageData.effective_role,
      docEpoch: pageData.doc_epoch ?? 1,
    };
  });

  app.all("/api/v1/*", async (request: FastifyRequest, reply: FastifyReply) => {
    return tracer.startActiveSpan(`gateway.proxy ${request.method} ${request.url}`, async (span) => {
      try {
        const authHeader = request.headers.authorization;
        if (!authHeader || !authHeader.toLowerCase().startsWith("bearer ")) {
          return reply.code(401).send({ detail: "Missing bearer token" });
        }

        const token = authHeader.slice(7).trim();
        let identity;
        try {
          identity = await verifyToken(token);
        } catch (err) {
          request.log.warn({ err }, "JWT validation failed");
          return reply.code(401).send({ detail: "Invalid or expired bearer token" });
        }

        const orgHeader = request.headers["x-nexus-org-id"];
        const rateKey =
          typeof orgHeader === "string" && orgHeader
            ? `org:${orgHeader}:user:${identity.subject}`
            : `user:${identity.subject}`;

        try {
          const rl = await rateLimiter.check(rateKey, config.rateLimitMaxRpm);
          reply.header("x-ratelimit-limit", String(rl.limit));
          reply.header("x-ratelimit-remaining", String(rl.remaining));
          reply.header("x-ratelimit-reset", String(rl.resetSeconds));
          if (!rl.allowed) {
            reply.header("retry-after", String(rl.resetSeconds));
            return reply.code(429).send({ detail: "Rate limit exceeded" });
          }
        } catch (err) {
          request.log.warn({ err }, "Rate limiter unavailable; failing open");
        }

        const routeMap: Array<[string, string]> = [
          ["/api/v1/ai", config.aiServiceUrl],
          ["/api/v1/telemetry", config.telemetryUrl],
          ["/api/v1/anomaly", config.anomalyUrl],
          ["/api/v1/incidents", config.incidentEngineUrl],
          ["/api/v1/remediations", config.remediatorUrl],
        ];
        const matched = routeMap.find(
          ([prefix]) => request.url === prefix || request.url.startsWith(`${prefix}/`),
        );
        const upstreamBase = matched ? matched[1] : config.coreApiUrl;
        const targetUrl = `${upstreamBase}${request.url}`;
        const forwardHeaders: Record<string, string> = {
          authorization: authHeader,
        };

        if (typeof request.headers["content-type"] === "string") {
          forwardHeaders["content-type"] = request.headers["content-type"];
        }
        if (config.internalAuthSecret) {
          Object.assign(forwardHeaders, signIdentityHeaders(config.internalAuthSecret, identity));
        }

        propagation.inject(context.active(), forwardHeaders);

        const hasBody = request.method !== "GET" && request.method !== "HEAD";
        const body =
          hasBody && request.body !== undefined
            ? typeof request.body === "string"
              ? request.body
              : JSON.stringify(request.body)
            : undefined;

        const upstream = await fetchImpl(targetUrl, {
          method: request.method,
          headers: forwardHeaders,
          body,
        });

        const responseText = await upstream.text();
        const contentType = upstream.headers.get("content-type");
        if (contentType) {
          reply.header("content-type", contentType);
        }

        span.setAttribute("http.status_code", upstream.status);
        return reply.code(upstream.status).send(responseText);
      } finally {
        span.end();
      }
    });
  });

  return app;
}

