import { NextRequest, NextResponse } from "next/server";

export async function GET(request: NextRequest): Promise<NextResponse> {
  const url = request.nextUrl;
  const code = url.searchParams.get("code");
  const state = url.searchParams.get("state");
  const expectedState = request.cookies.get("nexus_oidc_state")?.value;

  const appUrl = (process.env.NEXT_PUBLIC_APP_URL ?? "http://localhost:3000").replace(/\/+$/, "");
  if (!code || !state || !expectedState || state !== expectedState) {
    return NextResponse.redirect(`${appUrl}/?auth_error=invalid_state`);
  }

  const issuer = (process.env.OIDC_ISSUER_URL ?? "http://localhost:5556/dex").replace(/\/+$/, "");
  const tokenEndpoint = process.env.OIDC_TOKEN_URL ?? `${issuer}/token`;
  const clientId = process.env.OIDC_CLIENT_ID ?? "nexus-web";
  const clientSecret = process.env.OIDC_CLIENT_SECRET ?? "";

  const body = new URLSearchParams({
    grant_type: "authorization_code",
    code,
    redirect_uri: `${appUrl}/api/auth/callback`,
    client_id: clientId,
    client_secret: clientSecret,
  });

  const tokenRes = await fetch(tokenEndpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
    body: body.toString(),
  });

  if (!tokenRes.ok) {
    return NextResponse.redirect(`${appUrl}/?auth_error=token_exchange_failed`);
  }

  const tokenData = (await tokenRes.json()) as { id_token?: string; access_token?: string };
  const token = tokenData.id_token ?? tokenData.access_token;
  if (!token) {
    return NextResponse.redirect(`${appUrl}/?auth_error=missing_token`);
  }

  const response = NextResponse.redirect(`${appUrl}/`);
  response.cookies.delete("nexus_oidc_state");
  response.cookies.set("nexus_id_token", token, {
    httpOnly: true,
    sameSite: "lax",
    path: "/",
    maxAge: 60 * 60 * 8,
  });
  return response;
}
