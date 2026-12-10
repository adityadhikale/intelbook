// Session restore and refresh (PLAN.md M1, §19.3, §19.4).
//
// One refresh at a time, across every tab: refresh tokens rotate and the API treats an old
// one coming back as theft, so two tabs refreshing at once would end the session. A Web Lock
// makes tabs take turns; within a tab, callers share one promise.
import axios, { AxiosError } from "axios";

import type { SessionOut } from "@/api/generated/model";
import { useAuthStore } from "@/stores/authStore";

const AUTH = "/api/v1/intelbook/auth";
const LOCK_NAME = "intelbook-refresh";
const CHANNEL_NAME = "intelbook-auth";

// No interceptors: a refresh must never trigger another refresh.
const bare = axios.create({
  baseURL: process.env.NEXT_PUBLIC_API_BASE ?? "",
  withCredentials: true,
  timeout: 30_000,
});

/**
 * ok: new access token stored. refused: the API ended the session (sign in again).
 * unavailable: the API could not be reached or failed; the session may still be fine.
 */
export type RefreshResult = "ok" | "refused" | "unavailable";

let inflight: Promise<RefreshResult> | null = null;

async function withTabLock<T>(work: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== "undefined" ? navigator.locks : undefined;
  if (!locks) return work();
  return locks.request(LOCK_NAME, work);
}

async function doRefresh(): Promise<RefreshResult> {
  try {
    const response = await bare.post<{ data: SessionOut }>(`${AUTH}/refresh`, undefined, {
      headers: { "X-Request-ID": globalThis.crypto.randomUUID() },
    });
    useAuthStore.getState().setSession(response.data.data);
    return "ok";
  } catch (error) {
    const status = error instanceof AxiosError ? error.response?.status : undefined;
    // Only the API saying no ends the session; a network error or a 5xx does not.
    return status === 401 || status === 403 ? "refused" : "unavailable";
  }
}

/** Get a new access token with the refresh cookie. */
export function refreshSession(): Promise<RefreshResult> {
  inflight ??= withTabLock(doRefresh).finally(() => {
    inflight = null;
  });
  return inflight;
}

// One channel object per tab, used to send and to listen: a BroadcastChannel never delivers a
// message to the object that sent it, so a tab does not react to its own sign-out.
let sharedChannel: BroadcastChannel | null = null;

function channel(): BroadcastChannel | null {
  if (typeof BroadcastChannel === "undefined") return null;
  sharedChannel ??= new BroadcastChannel(CHANNEL_NAME);
  return sharedChannel;
}

/** Tell other tabs this browser signed out, so they leave too. */
export function announceSignOut(): void {
  channel()?.postMessage("signed-out");
}

/** Run `onSignOut` when another tab signs out. Returns an unsubscribe function. */
export function onOtherTabSignOut(onSignOut: () => void): () => void {
  const ch = channel();
  if (!ch) return () => undefined;
  const listener = (event: MessageEvent) => {
    if (event.data === "signed-out") onSignOut();
  };
  ch.addEventListener("message", listener);
  return () => ch.removeEventListener("message", listener);
}

export function loginPath(reason?: "expired" | "signedOut", next?: string): string {
  const params = new URLSearchParams();
  if (reason === "expired") params.set("reason", "expired");
  const safe = safeNext(next);
  if (safe) params.set("next", safe);
  const query = params.toString();
  return query ? `/login?${query}` : "/login";
}

/**
 * Only same-site paths may be a post-login destination (no open redirect). Browsers drop tabs
 * and newlines and read "\" as "/", so any of those is refused outright, and the result must
 * still resolve to this site.
 */
export function safeNext(next: string | null | undefined): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//")) return null;
  if (/[\u0000-\u001f\u007f\\]/.test(next)) return null;
  const base = "https://intelbook.invalid";
  let url: URL;
  try {
    url = new URL(next, base);
  } catch {
    return null;
  }
  if (url.origin !== base) return null;
  const path = url.pathname + url.search + url.hash;
  // Dot-segments can collapse "/.//evil.com" into "//evil.com", which a browser reads as
  // another site: check the normalised path again.
  if (path.startsWith("//")) return null;
  if (url.pathname === "/login" || url.pathname.startsWith("/login/")) return null;
  return path;
}

/** The session ended (refresh refused): clear state and go to the login page. */
export function sessionExpired(): void {
  useAuthStore.getState().clear();
  if (typeof window !== "undefined" && !window.location.pathname.startsWith("/login")) {
    window.location.assign(loginPath("expired"));
  }
}
