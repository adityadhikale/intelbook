import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { UserOut } from "@/api/generated/model";

import { useAuthStore } from "./authStore";

const MINUTE = 60_000;
const SERVER_NOW = Date.parse("2026-12-01T10:00:00Z");

function token(claims: object): string {
  const part = (value: object) =>
    btoa(JSON.stringify(value)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  return `${part({ alg: "HS256" })}.${part(claims)}.signature`;
}

/** The time left on a 15-minute token that has just arrived, by this computer's clock. */
function timeLeft(clockAheadMs: number, accessToken: string): number {
  vi.setSystemTime(SERVER_NOW + clockAheadMs);
  useAuthStore.getState().setSession({
    accessToken,
    expiresAt: new Date(SERVER_NOW + 15 * MINUTE).toISOString(),
    user: {} as UserOut,
  });
  return (useAuthStore.getState().expiresAt ?? 0) - Date.now();
}

describe("the expiry of the access token", () => {
  beforeEach(() => {
    vi.useFakeTimers();
  });
  afterEach(() => {
    useAuthStore.getState().clear();
    vi.useRealTimers();
  });

  it.each([0, 20 * MINUTE, 26 * 60 * MINUTE, -20 * MINUTE])(
    "is 15 minutes away on a computer whose clock is %i ms ahead",
    (ahead) => {
      expect(timeLeft(ahead, token({ iat: SERVER_NOW / 1000, name: "ü?>~" }))).toBe(15 * MINUTE);
    },
  );

  it("follows the server's time when the token cannot be read", () => {
    for (const unreadable of ["tok", "a.b.c", token({}), token({ iat: "now" })]) {
      expect(timeLeft(2 * MINUTE, unreadable)).toBe(13 * MINUTE);
    }
  });
});
