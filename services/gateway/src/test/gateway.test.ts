import assert from "node:assert/strict";
import { createHmac } from "node:crypto";
import { test } from "node:test";
import { buildApp } from "../app.js";
import { loadConfig } from "../config.js";
import { InMemoryRateLimiter } from "../rateLimit.js";

test("gateway rejects missing bearer token with 401", async () => {
  const config = loadConfig({ OIDC_ISSUER_URL: "http://issuer", OIDC_JWKS_URL: "http://issuer/keys" });
  const app = await buildApp({
    config: { ...config, otelEnabled: false },
    verifyToken: async () => ({ subject: "u1", email: "u1@test.local", displayName: "U1" }),
  });

  const res = await app.inject({ method: "GET", url: "/api/v1/me" });
  assert.equal(res.statusCode, 401);
  await app.close();
});

test("gateway signs verified identity headers and enforces rate limits", async () => {
  const secret = "test-gateway-secret";
  const config = loadConfig({
    CORE_API_URL: "http://core-api:8000",
    INTERNAL_AUTH_SECRET: secret,
    RATE_LIMIT_MAX_RPM: "2",
    OTEL_ENABLED: "false",
  });

  let capturedHeaders: Record<string, string> = {};
  const fakeFetch: typeof fetch = async (_input, init) => {
    capturedHeaders = (init?.headers ?? {}) as Record<string, string>;
    return new Response(JSON.stringify({ ok: true }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };

  const app = await buildApp({
    config,
    rateLimiter: new InMemoryRateLimiter(),
    verifyToken: async (token) => {
      if (token !== "valid-token") {
        throw new Error("bad token");
      }
      return { subject: "sub-123", email: "alice@acme.test", displayName: "Alice" };
    },
    fetchImpl: fakeFetch,
  });

  const r1 = await app.inject({
    method: "GET",
    url: "/api/v1/me",
    headers: { authorization: "Bearer valid-token" },
  });
  assert.equal(r1.statusCode, 200);
  assert.equal(capturedHeaders["x-nexus-user-sub"], "sub-123");
  assert.equal(capturedHeaders["x-nexus-user-email"], "alice@acme.test");

  const ts = capturedHeaders["x-nexus-timestamp"];
  const expectedSig = createHmac("sha256", secret)
    .update(`sub-123\nalice@acme.test\nAlice\n${ts}`)
    .digest("hex");
  assert.equal(capturedHeaders["x-nexus-signature"], expectedSig);

  const r2 = await app.inject({
    method: "GET",
    url: "/api/v1/me",
    headers: { authorization: "Bearer valid-token" },
  });
  assert.equal(r2.statusCode, 200);

  const r3 = await app.inject({
    method: "GET",
    url: "/api/v1/me",
    headers: { authorization: "Bearer valid-token" },
  });
  assert.equal(r3.statusCode, 429);
  await app.close();
});

test("gateway issues signed collab ticket after verifying Core API page access", async () => {
  const secret = "test-gateway-secret";
  const config = loadConfig({
    CORE_API_URL: "http://core-api:8000",
    COLLAB_PUBLIC_WS_URL: "ws://localhost:8081/ws",
    INTERNAL_AUTH_SECRET: secret,
    OTEL_ENABLED: "false",
  });

  const app = await buildApp({
    config,
    verifyToken: async () => ({ subject: "sub-1", email: "a@acme.test", displayName: "Alice" }),
    fetchImpl: async (input) => {
      const url = String(input);
      if (url.endsWith("/pages/page-allowed")) {
        return new Response(JSON.stringify({ effective_role: "editor", doc_epoch: 2 }), {
          status: 200,
          headers: { "content-type": "application/json" },
        });
      }
      return new Response(JSON.stringify({ detail: "Access denied" }), {
        status: 403,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const okRes = await app.inject({
    method: "POST",
    url: "/api/v1/collab/tickets",
    headers: { authorization: "Bearer valid", "content-type": "application/json" },
    payload: { pageId: "page-allowed" },
  });
  assert.equal(okRes.statusCode, 200);
  const okBody = okRes.json() as { ticket: string; wsUrl: string; role: string; docEpoch: number };
  assert.equal(okBody.wsUrl, "ws://localhost:8081/ws");
  assert.equal(okBody.role, "editor");
  assert.equal(okBody.docEpoch, 2);
  assert.ok(okBody.ticket.includes("."));

  const deniedRes = await app.inject({
    method: "POST",
    url: "/api/v1/collab/tickets",
    headers: { authorization: "Bearer valid", "content-type": "application/json" },
    payload: { pageId: "page-denied" },
  });
  assert.equal(deniedRes.statusCode, 403);
  await app.close();
});

test("gateway routes /api/v1/ai/* traffic to AI service with signed identity", async () => {
  const secret = "test-gateway-secret";
  const config = loadConfig({
    CORE_API_URL: "http://core-api:8000",
    AI_SERVICE_URL: "http://ai:8001",
    INTERNAL_AUTH_SECRET: secret,
    OTEL_ENABLED: "false",
  });

  let capturedUrl = "";
  const app = await buildApp({
    config,
    verifyToken: async () => ({ subject: "sub-1", email: "a@acme.test", displayName: "Alice" }),
    fetchImpl: async (input) => {
      capturedUrl = String(input);
      return new Response(JSON.stringify({ query: "test", results: [] }), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const res = await app.inject({
    method: "POST",
    url: "/api/v1/ai/search",
    headers: { authorization: "Bearer valid", "content-type": "application/json" },
    payload: { query: "test" },
  });
  assert.equal(res.statusCode, 200);
  assert.equal(capturedUrl, "http://ai:8001/api/v1/ai/search");
  await app.close();
});

test("gateway routes Phase 5 /api/v1/incidents and /api/v1/remediations traffic", async () => {
  const config = loadConfig({
    INCIDENT_ENGINE_URL: "http://incident-engine:8006",
    REMEDIATOR_URL: "http://remediator:8007",
    INTERNAL_AUTH_SECRET: "test-gateway-secret",
    OTEL_ENABLED: "false",
  });

  const captured: string[] = [];
  const app = await buildApp({
    config,
    verifyToken: async () => ({ subject: "sub-sre", email: "sre@acme.test", displayName: "SRE" }),
    fetchImpl: async (input) => {
      captured.push(String(input));
      return new Response(JSON.stringify([]), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    },
  });

  const r1 = await app.inject({
    method: "GET",
    url: "/api/v1/incidents",
    headers: { authorization: "Bearer valid" },
  });
  const r2 = await app.inject({
    method: "POST",
    url: "/api/v1/remediations/prop-1/approve",
    headers: { authorization: "Bearer valid" },
  });
  assert.equal(r1.statusCode, 200);
  assert.equal(r2.statusCode, 200);
  assert.deepEqual(captured, [
    "http://incident-engine:8006/api/v1/incidents",
    "http://remediator:8007/api/v1/remediations/prop-1/approve",
  ]);
  await app.close();
});

