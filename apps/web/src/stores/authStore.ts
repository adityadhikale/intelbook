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
  /** Access-token expiry, epoch milliseconds. */
  expiresAt: number | null;
  /** From the sign-in response; replaced by /auth/me (which adds permissions). */
  user: UserOut | null;
  me: MeOut | null;
  setSession: (session: IssuedSession) => void;
  setMe: (me: MeOut) => void;
  clear: () => void;
}

export const useAuthStore = create<AuthState>()((set) => ({
  status: "unknown",
  accessToken: null,
  expiresAt: null,
  user: null,
  me: null,
  setSession: ({ accessToken, expiresAt, user }) =>
    set({ status: "signedIn", accessToken, expiresAt: Date.parse(expiresAt), user }),
  setMe: (me) => set({ me, user: me }),
  clear: () => set({ status: "signedOut", accessToken: null, expiresAt: null, user: null, me: null }),
}));
