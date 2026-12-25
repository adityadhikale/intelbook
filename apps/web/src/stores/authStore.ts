// Auth state (PLAN.md §19.5): kept in memory only, never persisted. The refresh token is an
// HTTP-only cookie the page cannot read.
import { create } from "zustand";

import type { MeOut, UserOut } from "@/api/generated/model";

export type AuthStatus = "unknown" | "signedIn" | "signedOut";

export interface IssuedSession {
  accessToken: string;
  expiresAt: string;
  user: UserOut;
}

interface AuthState {
  status: AuthStatus;
  accessToken: string | null;
  /** Access-token expiry, epoch milliseconds by this computer's clock. Without the correction a
   * clock 15 minutes ahead sees every new token as expired and refreshes without end. */
  expiresAt: number | null;
  /** From the sign-in response; replaced by /auth/me (which adds permissions). */
  user: UserOut | null;
  me: MeOut | null;
  setSession: (session: IssuedSession) => void;
  setMe: (me: MeOut) => void;
  clear: () => void;
}

/** How far this computer's clock is ahead of the server's (negative: behind), in milliseconds.
 * The access token says when the server issued it, which is now. */
function clockAhead(accessToken: string): number {
  try {
    const payload = (accessToken.split(".")[1] ?? "").replace(/-/g, "+").replace(/_/g, "/");
    const { iat } = JSON.parse(atob(payload)) as { iat?: unknown };
    return typeof iat === "number" ? Date.now() - iat * 1000 : 0;
  } catch {
    return 0; // not a token we can read: trust the clock
  }
}

export const useAuthStore = create<AuthState>()((set) => ({
  status: "unknown",
  accessToken: null,
  expiresAt: null,
  user: null,
  me: null,
  setSession: ({ accessToken, expiresAt, user }) =>
    set({
      status: "signedIn",
      accessToken,
      expiresAt: Date.parse(expiresAt) + clockAhead(accessToken),
      user,
    }),
  setMe: (me) => set({ me, user: me }),
  clear: () => set({ status: "signedOut", accessToken: null, expiresAt: null, user: null, me: null }),
}));
