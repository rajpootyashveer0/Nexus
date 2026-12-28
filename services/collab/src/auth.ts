import { createHmac, timingSafeEqual } from "node:crypto";

export type WorkspaceRole = "owner" | "editor" | "viewer";

export interface CollabTicketClaims {
  subject: string;
  email: string;
  displayName: string;
  pageId: string;
  exp: number;
}

export interface PageAuthContext {
  pageId: string;
  role: WorkspaceRole;
  docEpoch: number;
  yjsStateB64: string | null;
}

export function signCollabTicket(
  secret: string,
  claims: Omit<CollabTicketClaims, "exp">,
  ttlSeconds = 60,
): string {
  const payload: CollabTicketClaims = {
    ...claims,
    exp: Math.floor(Date.now() / 1000) + ttlSeconds,
  };
  const encoded = Buffer.from(JSON.stringify(payload), "utf-8").toString("base64url");
  const sig = createHmac("sha256", secret).update(encoded).digest("hex");
  return `${encoded}.${sig}`;
}

export function verifyCollabTicket(
  secret: string,
  ticket: string,
  expectedPageId: string,
): CollabTicketClaims {
  const dotIdx = ticket.indexOf(".");
  if (dotIdx <= 0) {
    throw new Error("Malformed collab ticket");
  }
  const encoded = ticket.slice(0, dotIdx);
  const providedSig = ticket.slice(dotIdx + 1);
  const expectedSig = createHmac("sha256", secret).update(encoded).digest("hex");

  const providedBuf = Buffer.from(providedSig, "utf-8");
  const expectedBuf = Buffer.from(expectedSig, "utf-8");
  if (providedBuf.length !== expectedBuf.length || !timingSafeEqual(providedBuf, expectedBuf)) {
    throw new Error("Invalid collab ticket signature");
  }

  const parsed = JSON.parse(
    Buffer.from(encoded, "base64url").toString("utf-8"),
  ) as Partial<CollabTicketClaims>;

  if (
    typeof parsed.subject !== "string" ||
    typeof parsed.email !== "string" ||
    typeof parsed.displayName !== "string" ||
    typeof parsed.pageId !== "string" ||
    typeof parsed.exp !== "number"
  ) {
    throw new Error("Incomplete collab ticket claims");
  }

  if (parsed.exp < Math.floor(Date.now() / 1000)) {
    throw new Error("Expired collab ticket");
  }

  if (parsed.pageId !== expectedPageId) {
    throw new Error("Collab ticket page mismatch");
  }

  return parsed as CollabTicketClaims;
}

export function signCoreApiHeaders(
  secret: string,
  identity: { subject: string; email: string; displayName: string },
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

export type PageContextLoader = (
  identity: { subject: string; email: string; displayName: string },
  pageId: string,
) => Promise<PageAuthContext>;

export type SnapshotSaver = (
  identity: { subject: string; email: string; displayName: string },
  pageId: string,
  yjsStateB64: string,
  expectedDocEpoch: number,
  reason: string,
) => Promise<{ docEpoch: number }>;

export function createHttpPageContextLoader(
  coreApiUrl: string,
  internalSecret: string,
  fetchImpl: typeof fetch = fetch,
): PageContextLoader {
  return async (identity, pageId) => {
    const res = await fetchImpl(`${coreApiUrl}/api/v1/pages/${encodeURIComponent(pageId)}`, {
      method: "GET",
      headers: signCoreApiHeaders(internalSecret, identity),
    });
    if (!res.ok) {
      const err = new Error(`Core API rejected page access (${res.status})`);
      (err as Error & { statusCode?: number }).statusCode = res.status;
      throw err;
    }
    const data = (await res.json()) as {
      id: string;
      effective_role: WorkspaceRole | null;
      doc_epoch?: number;
      yjs_state_b64?: string | null;
    };
    if (!data.effective_role) {
      const err = new Error("User has no effective role on page");
      (err as Error & { statusCode?: number }).statusCode = 403;
      throw err;
    }
    return {
      pageId: data.id,
      role: data.effective_role,
      docEpoch: data.doc_epoch ?? 1,
      yjsStateB64: data.yjs_state_b64 ?? null,
    };
  };
}

export function createHttpSnapshotSaver(
  coreApiUrl: string,
  internalSecret: string,
  fetchImpl: typeof fetch = fetch,
): SnapshotSaver {
  return async (identity, pageId, yjsStateB64, expectedDocEpoch, reason) => {
    const res = await fetchImpl(
      `${coreApiUrl}/api/v1/pages/${encodeURIComponent(pageId)}/snapshot`,
      {
        method: "PUT",
        headers: {
          "content-type": "application/json",
          ...signCoreApiHeaders(internalSecret, identity),
        },
        body: JSON.stringify({
          yjs_state_b64: yjsStateB64,
          create_version: true,
          snapshot_reason: reason,
          expected_doc_epoch: expectedDocEpoch,
        }),
      },
    );
    if (!res.ok) {
      throw new Error(`Snapshot save failed (${res.status})`);
    }
    const data = (await res.json()) as { doc_epoch?: number };
    return { docEpoch: data.doc_epoch ?? expectedDocEpoch };
  };
}
