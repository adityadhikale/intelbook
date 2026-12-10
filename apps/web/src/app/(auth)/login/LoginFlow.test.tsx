import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ replace: vi.fn(), params: new URLSearchParams() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => nav.params,
}));

import { LoginFlow } from "@/app/(auth)/login/LoginFlow";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const user = { id: "u1", email: "a@crest.test", fullName: "Asha", role: "analyst", mfaEnabled: true };
const session = { accessToken: "tok", tokenType: "Bearer", expiresAt: "2099-01-01T00:00:00Z", user };

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  nav.replace.mockReset();
  nav.params = new URLSearchParams();
  useAuthStore.getState().clear();
});
afterEach(() => server.restore());

function typeCredentials() {
  fireEvent.change(screen.getByLabelText("Email"), { target: { value: "a@crest.test" } });
  fireEvent.change(screen.getByLabelText("Password"), { target: { value: "correct horse" } });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("LoginFlow", () => {
  it("has no sign-up or forgot-password link", () => {
    renderWithClient(<LoginFlow />);
    expect(screen.queryByRole("link")).toBeNull();
    expect(screen.queryByText(/sign up/i)).toBeNull();
  });

  it("signs in with password and MFA code, then goes to the next page", async () => {
    nav.params = new URLSearchParams("next=/admin/users");
    server.on("POST /auth/token", [200, ok({ mfaRequired: true, mfaTicket: "ticket-123" })]);
    server.on("POST /auth/mfa/verify", [200, ok(session)]);
    renderWithClient(<LoginFlow />);
    typeCredentials();
    const code = await screen.findByLabelText("6-digit code");
    fireEvent.change(code, { target: { value: "12a3456" } });
    expect((code as HTMLInputElement).value).toBe("123456");
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/admin/users"));
    expect(server.calls[1].body).toEqual({ mfaTicket: "ticket-123", code: "123456" });
    expect(useAuthStore.getState().accessToken).toBe("tok");
  });

  it("shows the API's message and clears the password on failure", async () => {
    server.on("POST /auth/token", [401, fail("Email or password is incorrect.", "BAD_CREDENTIALS")]);
    renderWithClient(<LoginFlow />);
    typeCredentials();
    expect(await screen.findByText("Email or password is incorrect.")).toBeInTheDocument();
    expect((screen.getByLabelText("Password") as HTMLInputElement).value).toBe("");
    expect(nav.replace).not.toHaveBeenCalled();
  });

  it("explains an expired session", () => {
    nav.params = new URLSearchParams("reason=expired");
    renderWithClient(<LoginFlow />);
    expect(screen.getByText("Your session expired. Please sign in again.")).toBeInTheDocument();
  });

  it("never redirects off-site after sign-in", async () => {
    nav.params = new URLSearchParams("next=//evil.example");
    server.on("POST /auth/token", [200, ok({ ...session, user: { ...user, mfaEnabled: false } })]);
    renderWithClient(<LoginFlow />);
    typeCredentials();
    await waitFor(() => expect(nav.replace).toHaveBeenCalledWith("/dashboard"));
  });
});
