import { describe, expect, it, vi } from "vitest";

import { announceSignOut, loginPath, onOtherTabSignOut, safeNext } from "@/lib/session";

describe("post-login destination", () => {
  it.each([
    ["/admin/users", "/admin/users"],
    ["/clients/1?tab=x", "/clients/1?tab=x"],
    ["https://evil.example", null],
    ["//evil.example", null],
    ["/\\evil.example", null],
    ["/login?next=/x", null],
    ["/login", null],
    ["/login#x", null],
    ["/loginx", "/loginx"],
    ["/\t/evil.example", null],
    ["/\n/evil.example", null],
    ["/%09/evil.example", "/%09/evil.example"],
    ["/a/../../evil", "/evil"],
    ["/.//evil.example", null],
    ["/%2e//evil.example", null],
    ["/a/..//evil.example", null],
    ["/%2e%2e//evil.example", null],
    ["", null],
    [null, null],
  ])("safeNext(%s) = %s", (input, expected) => {
    expect(safeNext(input)).toBe(expected);
  });

  it("builds the login path", () => {
    expect(loginPath()).toBe("/login");
    expect(loginPath("expired")).toBe("/login?reason=expired");
    expect(loginPath("expired", "/admin/users")).toBe("/login?reason=expired&next=%2Fadmin%2Fusers");
    expect(loginPath(undefined, "//evil")).toBe("/login");
  });
});

describe("sign-out across tabs", () => {
  it("a tab does not react to its own sign-out", async () => {
    const own = vi.fn();
    const unsubscribe = onOtherTabSignOut(own);
    const other = new BroadcastChannel("intelbook-auth");
    const seen = new Promise((resolve) => other.addEventListener("message", resolve, { once: true }));
    announceSignOut();
    await seen;
    await new Promise((r) => setTimeout(r, 20));
    expect(own).not.toHaveBeenCalled();
    other.postMessage("signed-out");
    await vi.waitFor(() => expect(own).toHaveBeenCalledOnce());
    unsubscribe();
    other.close();
  });
});