import type { APIRoute } from "astro";
import { apiFetch } from "../../lib/api";

// Catch-all proxy: forwards every /api/* request to the FastAPI backend,
// stripping the /api prefix so /api/auth/login → /auth/login on the backend.
export const ALL: APIRoute = async ({ request, params }) => {
  const path = params.path ?? "";
  const url = new URL(request.url);
  const backendPath = `/${path}${url.search}`;
  const cookieHeader = request.headers.get("cookie") ?? "";

  // Read as raw bytes, not text: text() decodes as UTF-8, which is lossy
  // for binary bodies (file uploads, image responses) - it silently
  // corrupts them rather than erroring, so this has to be arrayBuffer()
  // even though most requests here are plain JSON.
  const body = ["GET", "HEAD"].includes(request.method) ? undefined : await request.arrayBuffer();

  const forwarded: Record<string, string> = {
    "Content-Type": request.headers.get("content-type") ?? "application/json",
  };
  // API keys, and the User-Agent the backend names signed-in devices from.
  for (const name of ["authorization", "x-api-key", "user-agent"]) {
    const value = request.headers.get(name);
    if (value) forwarded[name] = value;
  }

  let upstreamRes: Response;
  try {
    upstreamRes = await apiFetch(backendPath, {
      method: request.method,
      cookies: cookieHeader,
      body: body && body.byteLength > 0 ? body : undefined,
      headers: forwarded,
    });
  } catch (e) {
    return new Response(JSON.stringify({ detail: "Could not reach backend" }), {
      status: 502,
      headers: { "content-type": "application/json" },
    });
  }

  const headers = new Headers();
  const contentType = upstreamRes.headers.get("content-type");
  if (contentType) headers.set("content-type", contentType);
  const cacheControl = upstreamRes.headers.get("cache-control");
  if (cacheControl) headers.set("cache-control", cacheControl);
  const contentDisposition = upstreamRes.headers.get("content-disposition");
  if (contentDisposition) headers.set("content-disposition", contentDisposition);
  // One append per cookie: /auth/2fa/verify clears the challenge cookie and
  // sets the session cookie, and headers.get() would collapse the two into a
  // single comma-joined value the browser cannot read.
  for (const setCookie of upstreamRes.headers.getSetCookie()) {
    headers.append("set-cookie", setCookie);
  }

  const responseBody = upstreamRes.status === 204 ? null : await upstreamRes.arrayBuffer();

  return new Response(responseBody, { status: upstreamRes.status, headers });
};
