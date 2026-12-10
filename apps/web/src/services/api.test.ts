import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({
  refreshSession: vi.fn<() => Promise<"ok" | "refused" | "unavailable">>(),
  sessionExpired: vi.fn(),
}));
vi.mock("@/lib/session", () => session);

import { ApiError, api, toApiError } from "@/services/api";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";

const user = { id: "u1", email: "a@crest.test", fullName: "A", role: "analyst" as const, mfaEnabled: false };

function signIn(token: string, expiresInMs = 10 * 60_000) {
  useAuthStore.getState().setSession({
    accessToken: token,
    expiresAt: new Date(Date.now() + expiresInMs).toISOString(),
    user,
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  session.refreshSession.mockReset();
  session.sessionExpired.mockReset();
  useAuthStore.getState().clear();
});
afterEach(() => server.restore());

describe("api client", () => {
  it("sends the access token and a request ID", async () => {
    signIn("tok-1");
    server.on("GET /auth/me", [200, ok({})]);
    await api.get("/api/v1/intelbook/auth/me");
    expect(server.calls[0].auth).toBe("Bearer tok-1");
  });

  it("refreshes first when the token is about to expire", async () => {
    signIn("old", 10_000); // inside the 30 s lead
    session.refreshSession.mockImplementation(async () => {
      signIn("new");
      return "ok" as const;
    });
    server.on("GET /x", [200, ok(1)]);
    await api.get("/api/v1/intelbook/x");
    expect(session.refreshSession).toHaveBeenCalledOnce();
    expect(server.calls[0].auth).toBe("Bearer new");
  });

  it("retries once after a 401 when a refresh succeeds", async () => {
    signIn("old");
    let first = true;
    server.on("GET /x", () => {
      if (first) {
        first = false;
        return [401, fail("Not authenticated.", "TOKEN_INVALID")];
      }
      return [200, ok("fine")];
    });
    session.refreshSession.mockImplementation(async () => {
      signIn("new");
      return "ok" as const;
    });
    const response = await api.get("/api/v1/intelbook/x");
    expect(response.data.data).toBe("fine");
    expect(server.calls.map((c) => c.auth)).toEqual(["Bearer old", "Bearer new"]);
  });

  it("ends the session when the refresh is refused", async () => {
    signIn("old");
    server.on("GET /x", [401, fail("Not authenticated.", "TOKEN_INVALID")]);
    session.refreshSession.mockResolvedValue("refused");
    await expect(api.get("/api/v1/intelbook/x")).rejects.toBeInstanceOf(ApiError);
    expect(session.sessionExpired).toHaveBeenCalledOnce();
  });

  it("keeps the session when the API cannot be reached for a refresh", async () => {
    signIn("old");
    server.on("GET /x", [401, fail("Not authenticated.", "TOKEN_INVALID")]);
    session.refreshSession.mockResolvedValue("unavailable");
    const error = await api.get("/api/v1/intelbook/x").catch((e: unknown) => e);
    expect((error as ApiError).status).toBe(0);
    expect(session.sessionExpired).not.toHaveBeenCalled();
    expect(useAuthStore.getState().accessToken).toBe("old");
  });

  it("does not refresh or retry a 401 that answers the request (wrong MFA code)", async () => {
    signIn("tok");
    server.on("POST /auth/mfa/confirm", [401, fail("That code is not right.", "MFA_INVALID")]);
    const error = await api.post("/api/v1/intelbook/auth/mfa/confirm", { code: "000000" }).catch((e: unknown) => e);
    expect((error as ApiError).code).toBe("MFA_INVALID");
    expect(server.calls).toHaveLength(1);
    expect(session.refreshSession).not.toHaveBeenCalled();
    expect(session.sessionExpired).not.toHaveBeenCalled();
  });

  it("goes to sign-in without a refresh when the session itself has ended", async () => {
    signIn("tok");
    server.on("GET /x", [401, fail("Your session expired.", "SESSION_EXPIRED")]);
    await expect(api.get("/api/v1/intelbook/x")).rejects.toBeInstanceOf(ApiError);
    expect(session.refreshSession).not.toHaveBeenCalled();
    expect(session.sessionExpired).toHaveBeenCalledOnce();
  });

  it("cancels the request when a refresh before it is refused", async () => {
    signIn("old", 10_000);
    session.refreshSession.mockResolvedValue("refused");
    await expect(api.get("/api/v1/intelbook/x")).rejects.toBeInstanceOf(ApiError);
    expect(server.calls).toHaveLength(0);
    expect(session.sessionExpired).toHaveBeenCalledOnce();
  });

  it("does not try to refresh for a request sent without a token", async () => {
    server.on("POST /auth/token", [401, fail("Email or password is incorrect.", "BAD_CREDENTIALS")]);
    const error = await api.post("/api/v1/intelbook/auth/token", {}).catch((e: unknown) => e);
    expect(session.refreshSession).not.toHaveBeenCalled();
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).message).toBe("Email or password is incorrect.");
    expect((error as ApiError).code).toBe("BAD_CREDENTIALS");
  });

  it("turns a network failure into a readable message", () => {
    expect(toApiError(new Error("x")).message).toMatch(/something went wrong/i);
  });
});
