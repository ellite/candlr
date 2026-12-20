import type { APIContext } from "astro";
import { defineMiddleware } from "astro:middleware";
import { apiFetch } from "./lib/api";
import { applySetCookies } from "./lib/cookies";
import { paraglideMiddleware } from "./paraglide/server.js";
import { cookieMaxAge, cookieName, isLocale } from "./paraglide/runtime.js";
import { setAccountLocale } from "./lib/ui-locale";

const PUBLIC_PAGES = [
  "/login",
  "/two-factor",
  "/register",
  "/oidc-start",
  "/oidc-callback",
  "/forgot-password",
  "/reset-password",
  // Read-only shared calendars; the token in the URL is the credential.
  "/shared/",
];

const PUBLIC_API_ROUTES = [
  "/api/health",
  "/api/client/config",
  "/api/client/device",
  "/api/auth/login",
  "/api/auth/2fa/verify",
  "/api/auth/register",
  "/api/auth/logout",
  "/api/auth/registration-status",
  "/api/auth/password-reset-status",
  "/api/auth/forgot-password",
  "/api/auth/reset-password",
  "/api/oidc/config",
  "/api/oidc/authorize",
  "/api/oidc/exchange",
  // Trailing slash matters: only the token-in-URL .ics route is public, not
  // the session-authenticated /api/calendar/feed management endpoints.
  "/api/calendar/feed/",
  // Same idea for shared web views: only the token-in-URL read routes
  // (/api/share/..., singular) are public, never /api/shares management.
  "/api/share/",
];

const SECURITY_HEADERS: Record<string, string> = {
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "strict-origin-when-cross-origin",
  "Content-Security-Policy":
    "default-src 'self'; " +
    "script-src 'self' 'unsafe-inline'; " +
    "style-src 'self' 'unsafe-inline'; " +
    "img-src 'self' data: blob:; " +
    "connect-src 'self'; " +
    "font-src 'self'; " +
    "frame-ancestors 'none';",
};

function withHeaders(response: Response, pathname: string): Response {
  for (const [key, value] of Object.entries(SECURITY_HEADERS)) {
    response.headers.set(key, value);
  }
  // Keep the secret token out of referrers and search indexes.
  if (pathname.startsWith("/shared/") || pathname.startsWith("/api/share/")) {
    response.headers.set("Referrer-Policy", "no-referrer");
    response.headers.set("X-Robots-Tag", "noindex, nofollow");
  }
  if (pathname === "/connect") {
    response.headers.set("Cache-Control", "no-store");
    response.headers.set("Referrer-Policy", "no-referrer");
    response.headers.set("X-Robots-Tag", "noindex, nofollow");
  }
  return response;
}

// "Keep me logged in" sessions slide: each page load or change pushes the
// expiry out again. Only pages and writes count, so a grid of photo requests
// doesn't each cost a round trip. The backend decides whether the session
// needs it and answers with a fresh cookie only then; a failure here must
// never get in the way of the request itself.
async function slideSession(context: APIContext): Promise<void> {
  const { pathname } = context.url;
  const isRead = context.request.method === "GET" || context.request.method === "HEAD";
  if (pathname.startsWith("/api/") && isRead) return;
  try {
    const res = await apiFetch("/auth/refresh", {
      method: "POST",
      cookies: context.request.headers.get("cookie") ?? "",
    });
    if (res.ok) applySetCookies(context.cookies, res.headers);
  } catch {}
}

// A signed-in browser with no candlr_language cookie (a new device, or the
// first request after an SSO login) gets its language from the account, so it
// renders in the right language straight away instead of waiting for a visit
// to Settings. The cookie is then set so client-side scripts, which can't see
// the account, resolve the same language. A failed lookup just means English
// (or whatever the cookie says) for this request.
async function resolveAccountLocale(context: APIContext): Promise<void> {
  if (context.cookies.get(cookieName)?.value) return;
  try {
    const res = await apiFetch("/auth/me", { cookies: context.request.headers.get("cookie") ?? "" });
    if (!res.ok) return;
    const { language } = (await res.json()) as { language?: string };
    if (language && isLocale(language)) {
      setAccountLocale(context.request, language);
      context.cookies.set(cookieName, language, { path: "/", sameSite: "lax", maxAge: cookieMaxAge });
    }
  } catch {}
}

// Pages render in the visitor's language; the API routes render no UI text, so
// they skip the wrapper (it clones the request, which matters for uploads).
function render(context: APIContext, next: () => Promise<Response>): Promise<Response> {
  if (context.url.pathname.startsWith("/api/")) return next();
  return paraglideMiddleware(context.request, () => next());
}

export const onRequest = defineMiddleware(async (context, next) => {
  const { pathname } = context.url;

  if (
    PUBLIC_PAGES.some((r) => pathname.startsWith(r)) ||
    PUBLIC_API_ROUTES.some((r) => pathname.startsWith(r)) ||
    pathname.startsWith("/_astro")
  ) {
    return withHeaders(await render(context, next), pathname);
  }

  // API keys are checked by the backend, so these requests need no cookie.
  const authorization = context.request.headers.get("authorization") ?? "";
  if (pathname.startsWith("/api/") && (context.request.headers.has("x-api-key") || /^Bearer cnd_/i.test(authorization))) {
    return withHeaders(await next(), pathname);
  }

  const token = context.cookies.get("candlr_token");
  if (!token?.value) {
    // API clients need JSON 401s instead of a successful HTML login page.
    // Keep anonymous access limited to the explicit public routes above.
    if (pathname.startsWith("/api/")) return withHeaders(new Response(
      JSON.stringify({ detail: "Not authenticated" }),
      { status: 401, headers: { "Content-Type": "application/json", "Cache-Control": "no-store" } },
    ), pathname);
    if (pathname === "/connect") return withHeaders(context.redirect(`/login?next=${encodeURIComponent(pathname + context.url.search)}`), pathname);
    return context.redirect("/login");
  }

  if (!pathname.startsWith("/api/")) await resolveAccountLocale(context);
  const response = await render(context, next);
  await slideSession(context);
  return withHeaders(response, pathname);
});
