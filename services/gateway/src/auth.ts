import { createHmac } from "node:crypto";
import { createRemoteJWKSet, jwtVerify } from "jose";
import type { GatewayConfig } from "./config.js";

export interface VerifiedIdentity {
  subject: string;
  email: string;
  displayName: string;
}

export type TokenVerifier = (token: string) => Promise<VerifiedIdentity>;

export function createOidcTokenVerifier(config: GatewayConfig): TokenVerifier {
  const jwks = createRemoteJWKSet(new URL(config.oidcJwksUrl));

  return async (token: string): Promise<VerifiedIdentity> => {
    const { payload } = await jwtVerify(token, jwks, {
      issuer: config.oidcIssuerUrl,
      audience: config.oidcAudience,
    });

    const subject = payload.sub;
    const email = payload.email;
    if (typeof subject !== "string" || !subject) {
      throw new Error("Token missing sub claim");
    }
    if (typeof email !== "string" || !email) {
      throw new Error("Token missing email claim");
    }
    const name =
      (typeof payload.name === "string" && payload.name) ||
      (typeof payload.preferred_username === "string" && payload.preferred_username) ||
      email.split("@")[0];

    return {
      subject,
      email,
      displayName: name,
    };
  };
}

export function signIdentityHeaders(
  secret: string,
  identity: VerifiedIdentity,
  timestampSeconds: number = Math.floor(Date.now() / 1000),
): Record<string, string> {
  const ts = String(timestampSeconds);
  const message = `${identity.subject}\n${identity.email}\n${identity.displayName}\n${ts}`;
  const signature = createHmac("sha256", secret).update(message).digest("hex");

  return {
    "x-nexus-user-sub": identity.subject,
    "x-nexus-user-email": identity.email,
    "x-nexus-user-name": identity.displayName,
    "x-nexus-timestamp": ts,
    "x-nexus-signature": signature,
  };
}

export function signCollabTicket(
  secret: string,
  claims: VerifiedIdentity & { pageId: string },
  ttlSeconds = 60,
): string {
  const payload = {
    subject: claims.subject,
    email: claims.email,
    displayName: claims.displayName,
    pageId: claims.pageId,
    exp: Math.floor(Date.now() / 1000) + ttlSeconds,
  };
  const encoded = Buffer.from(JSON.stringify(payload), "utf-8").toString("base64url");
  const signature = createHmac("sha256", secret).update(encoded).digest("hex");
  return `${encoded}.${signature}`;
}

