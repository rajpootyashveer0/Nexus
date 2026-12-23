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

