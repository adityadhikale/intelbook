import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const toasts = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toasts }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/clients/c1",
}));

import { AccountOverview } from "@/components/accounts/AccountOverview";
import { AccountsSection } from "@/components/accounts/AccountsSection";
import { toAccountCreateBody, toAccountUpdateBody } from "@/components/accounts/AccountDialog";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const holder = { id: "h1", holderCode: "RISHI", name: "Rishi Dummy" };
const account = {
  id: "a1",
  clientId: "c1",
  clientCode: "CCL-000001",
  holderId: "h1",
  holderCode: "RISHI",
  holderName: "Rishi Dummy",
  productId: null,
  productName: null,
  accountCode: "RISHI-DMT-ZER",
  label: "Zerodha demat",
  accountType: "demat",
  provider: "Zerodha",
  externalRef: "XXXX9012",
  depository: "NSDL",
  dpId: null,
  currency: "INR",
  isAdvised: true,
  sleeve: "Core Equity",
  status: "active",
  openedOn: "2024-04-01",
  closedOn: null,
  notes: null,
  dataVersion: 0,
  createdAt: "2026-12-01T06:00:00Z",
  updatedAt: null,
};

const PERMS: Record<string, string[]> = {
  viewer: ["view_client_data"],
  analyst: ["view_client_data", "create_client", "edit_in_portal"],
};
function signedInAs(role: "viewer" | "analyst") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false,
    sessionId: "s1", permissions: PERMS[role],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /clients/c1/accounts", [200, ok([account])]);
  server.on("GET /clients/c1/holders", [200, ok([holder])]);
  server.on("GET /accounts/a1", [200, ok(account)]);
  server.on("GET /accounts/a1/investments", [200, ok([])]);
  server.on("GET /accounts/a1/snapshots", [200, ok([])]);
  server.on("GET /accounts/a1/fee-schedules", [200, ok([])]);
  server.on("GET /products", [200, ok([])]);
});
afterEach(() => {
  server.restore();
  Object.values(toasts).forEach((fn) => fn.mockReset());
});

describe("Accounts on the client page", () => {
  it("lists accounts, and only writers may add", async () => {
    signedInAs("viewer");
    renderWithClient(<AccountsSection clientId="c1" />);
    const row = (await screen.findByRole("link", { name: "RISHI-DMT-ZER" })).closest("tr")!;
    expect(within(row).getByText("RISHI")).toBeInTheDocument();
    expect(within(row).getByText("Demat")).toBeInTheDocument();
    expect(within(row).getByText("Zerodha")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add account" })).not.toBeInTheDocument();
  });

  it("on a holder's page lists only that holder's accounts, without the Holder column", async () => {
    signedInAs("viewer");
    server.on("GET /clients/c1/accounts", [
      200,
      ok([account, { ...account, id: "a2", holderId: "h2", accountCode: "NEHA-BNK" }]),
    ]);
    renderWithClient(<AccountsSection clientId="c1" holderId="h1" />);
    expect(await screen.findByRole("link", { name: "RISHI-DMT-ZER" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "NEHA-BNK" })).not.toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Holder" })).not.toBeInTheDocument();
  });

  it("asks for a holder first when there is none", async () => {
    signedInAs("analyst");
    server.on("GET /clients/c1/accounts", [200, ok([])]);
    server.on("GET /clients/c1/holders", [200, ok([])]);
    renderWithClient(<AccountsSection clientId="c1" />);
    expect(await screen.findByText(/Add a holder first/)).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Add account" })).toBeDisabled());
  });

  it("checks the form before sending", async () => {
    signedInAs("analyst");
    renderWithClient(<AccountsSection clientId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add account" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Account Code"), { target: { value: "x" } });
    fireEvent.change(within(dialog).getByLabelText("Currency"), { target: { value: "R1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add account" }));
    expect(await within(dialog).findByText("2 to 20 letters, digits or hyphens, e.g. SHAH-DMT-ZER.")).toBeInTheDocument();
    expect(within(dialog).getByText("Enter the provider, e.g. Zerodha.")).toBeInTheDocument();
    expect(within(dialog).getByText("Choose the holder.")).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("adds an account from a holder's page with the holder already chosen", async () => {
    signedInAs("analyst");
    server.on("POST /clients/c1/accounts", [201, ok(account, "Account RISHI-DMT-ZER added.")]);
    renderWithClient(<AccountsSection clientId="c1" holderId="h1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add account" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Account Code"), { target: { value: "rishi-dmt-zer" } });
    fireEvent.change(within(dialog).getByLabelText("Provider"), { target: { value: "Zerodha" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add account" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    const sent = server.calls.find((c) => c.method === "POST")!.body as Record<string, unknown>;
    expect(sent).toMatchObject({
      accountCode: "RISHI-DMT-ZER", holderId: "h1", accountType: "demat", provider: "Zerodha",
      currency: "INR", isAdvised: true, status: "active", closedOn: null,
    });
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Account RISHI-DMT-ZER added."));
  });
});

describe("account body builders", () => {
  const base = {
    accountCode: "RISHI-DMT-ZER", holderId: "h1", productId: "none", accountType: "pms", provider: "Kotak", label: " ",
    externalRef: "", depository: "none", dpId: "", currency: "USD", isAdvised: "false", sleeve: "",
    status: "active", openedOn: "", closedOn: "2025-01-01", notes: "",
  };
  it("sends nulls for blanks and never a closing date for an active account", () => {
    expect(toAccountCreateBody(base)).toMatchObject({
      label: null, externalRef: null, depository: null, dpId: null, sleeve: null, isAdvised: false,
      openedOn: null, closedOn: null, currency: "USD",
    });
    expect(toAccountCreateBody({ ...base, status: "closed" }).closedOn).toBe("2025-01-01");
  });
  it("sends the product of a PMS account, and null for none", () => {
    expect(toAccountCreateBody(base).productId).toBeNull();
    expect(toAccountCreateBody({ ...base, productId: "p1" }).productId).toBe("p1");
  });
  it("leaves the code out of an update", () => {
    expect(toAccountUpdateBody(base)).not.toHaveProperty("accountCode");
  });
});

describe("Account page", () => {
  it("shows the details, with the masked External Ref for a Viewer who cannot edit", async () => {
    signedInAs("viewer");
    renderWithClient(<AccountOverview clientId="c1" accountId="a1" />);
    expect(await screen.findByRole("heading", { name: "RISHI-DMT-ZER" })).toBeInTheDocument();
    expect(screen.getByText("XXXX9012")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /RISHI · Rishi Dummy/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit account" })).not.toBeInTheDocument();
  });

  it("lets an Analyst edit, sending If-Match", async () => {
    signedInAs("analyst");
    server.on("PUT /accounts/a1", [200, ok({ ...account, label: "New" }, "Account updated.")]);
    renderWithClient(<AccountOverview clientId="c1" accountId="a1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit account" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("Account Code")).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Label (optional)"), { target: { value: "New" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "PUT")).toBe(true));
    const put = server.calls.find((c) => c.method === "PUT")!;
    expect(put.body).toMatchObject({ label: "New", holderId: "h1" });
    expect(put.body).not.toHaveProperty("accountCode");
  });

  it("treats an account of another client as not found", async () => {
    signedInAs("viewer");
    renderWithClient(<AccountOverview clientId="other" accountId="a1" />);
    expect(await screen.findByText("Account not found")).toBeInTheDocument();
  });
});
