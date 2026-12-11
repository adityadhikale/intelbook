// Route protection and security headers (PLAN.md §19.4, §19.8), and the proxy secret on API
// calls (PLAN.md §21.0).
//
// Protection here is a convenience: a page request without the `ib_session` hint cookie goes
// to /login. The hint holds no secret; the API checks every request itself.
//
// /api/* is forwarded here to the API at IB_API_ORIGIN, so cookies stay same-origin (locally
// and on Vercel alike). When IB_PROXY_SECRET is set (staging and prod: a server-only variable,
// never NEXT_PUBLIC_), it is added to each forwarded request so the API can refuse calls made
// around the web app. Both are read at run time.
import { NextResponse, type NextRequest } from "next/server";

const PUBLIC_PATHS = ["/login", "/invite/", "/reset/"];
const SESSION_HINT = "ib_session";
const PROXY_SECRET_HEADER = "x-ib-proxy-secret";

function forwardToApi(request: NextRequest) {
  const headers = new Headers(request.headers);
  headers.delete(PROXY_SECRET_HEADER); // never let the browser supply it
  const secret = process.env.IB_PROXY_SECRET;
  if (secret) headers.set(PROXY_SECRET_HEADER, secret);
  const { pathname, search } = request.nextUrl;
  const target = new URL(pathname + search, process.env.IB_API_ORIGIN ?? "http://127.0.0.1:8000");
  return NextResponse.rewrite(target, { request: { headers } });
}

function isPublic(pathname: string): boolean {
  return PUBLIC_PATHS.some((p) => pathname === p || pathname.startsWith(p));
}

function contentSecurityPolicy(nonce: string, dev: boolean): string {
  const apiOrigin = process.env.NEXT_PUBLIC_API_BASE ?? "";
  return [
    "default-src 'self'",
    // Next.js puts the nonce on its own scripts; 'strict-dynamic' lets those load chunks.
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    // Component libraries set inline style attributes (positioning, animations).
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self'",
    `connect-src 'self'${apiOrigin ? ` ${apiOrigin}` : ""}${dev ? " ws:" : ""}`,
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

export function middleware(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  if (pathname.startsWith("/api/")) return forwardToApi(request);

  if (!isPublic(pathname) && !request.cookies.has(SESSION_HINT)) {
    const login = request.nextUrl.clone();
    login.pathname = "/login";
    login.search = "";
    if (pathname !== "/" && pathname !== "/dashboard") login.searchParams.set("next", pathname + search);
    return NextResponse.redirect(login);
  }

  const nonce = btoa(crypto.randomUUID());
  const csp = contentSecurityPolicy(nonce, process.env.NODE_ENV === "development");
  const requestHeaders = new Headers(request.headers);
  requestHeaders.set("x-nonce", nonce);
  requestHeaders.set("Content-Security-Policy", csp);

  const response = NextResponse.next({ request: { headers: requestHeaders } });
  response.headers.set("Content-Security-Policy", csp);
  response.headers.set("X-Frame-Options", "DENY");
  response.headers.set("X-Content-Type-Options", "nosniff");
  response.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  response.headers.set("Permissions-Policy", "camera=(), microphone=(), geolocation=()");
  response.headers.set("Cross-Origin-Opener-Policy", "same-origin");
  if (process.env.NODE_ENV === "production") {
    response.headers.set("Strict-Transport-Security", "max-age=31536000; includeSubDomains");
  }
  // Pages show personal and client data: never keep them in shared caches.
  response.headers.set("Cache-Control", "no-store");
  return response;
}

export const config = {
  // Pages (not anything of Next.js itself or the icon), and the API proxy.
  matcher: ["/((?!api/|_next/|icon.svg|favicon.ico).*)", "/api/:path*"],
};
