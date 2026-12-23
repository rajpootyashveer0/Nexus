import { randomBytes } from "node:crypto";
import { NextResponse } from "next/server";

export async function GET(): Promise<NextResponse> {
  const publicIssuer = (process.env.OIDC_PUBLIC_ISSUER_URL ?? "http://localhost:5556/dex").replace(
    /\/+$/,
    "",
  );
  const appUrl = (process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/+$/, "");
  const clientId = process.env.OIDC_CLIENT_ID ?? "nexus-web";
  const state = randomBytes(16).toString("hex");

  const params = new URLSearchParams({
    client_id: clientId,
    redirect_uri: `${appUrl}/api/auth/callback`,
    response_type: "code",
    scope: "openid profile email",
    state,
  });

  const response = NextResponse.redirect(`${publicIssuer}/auth?${params.toString()}`);
  response.cookies.set("nexus_oidc_state", state, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 300,
  });
  return response;
}

