import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const toasts = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() }));
const nav = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("sonner", () => ({ toast: toasts }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
  usePathname: () => "/instruments",
}));

import { InstrumentOverview } from "@/components/instruments/InstrumentOverview";
import { InstrumentsList } from "@/components/instruments/InstrumentsList";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const instrument = {
  id: "i1",
  isin: "INE000A01010",
  name: "Test One Industries Limited",
  shortName: null,
  assetClass: "equity",
  subClass: null,
  nseSymbol: "TESTONE",
  bseCode: "500001",
  amfiCode: null,
  ticker: null,
  exchange: "NSE",
  country: "IN",
  currency: "INR",
  sector: "Textiles",
  crestSector: null,
  mfCategory: null,
  plan: null,
  option: null,
  expenseRatio: null,
  status: "active",
  mergedIntoId: null,
  mergedIntoName: null,
  verifiedAt: null,
  source: "nse",
  dataVersion: 0,
  createdAt: "2026-12-01T06:00:00Z",
  updatedAt: null,
  aliases: [{ id: "al1", alias: "test one industries", aliasType: "name", confirmed: false, createdAt: "2026-12-01T06:00:00Z" }],
};
const { aliases: _aliases, ...listed } = instrument;
void _aliases;

const PERMS: Record<string, string[]> = {
  viewer: ["view_client_data"],
  admin: ["view_client_data", "create_client", "edit_in_portal", "manage_users"],
};
function signedInAs(role: "viewer" | "admin") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false,
    sessionId: "s1", permissions: PERMS[role],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /instruments", () => [200, { ...ok([listed]), meta: { page: 1, pageSize: 50, total: 1 } }]);
  server.on("GET /instruments/i1", [200, ok(instrument)]);
});
afterEach(() => {
  server.restore();
  nav.push.mockReset();
  Object.values(toasts).forEach((fn) => fn.mockReset());
});

describe("Instruments list", () => {
  it("lists instruments and searches by what is typed; only an Admin may add", async () => {
    signedInAs("viewer");
    renderWithClient(<InstrumentsList />);
    const row = (await screen.findByRole("link", { name: "Test One Industries Limited" })).closest("tr")!;
    expect(within(row).getByText("INE000A01010")).toBeInTheDocument();
    expect(within(row).getByText("TESTONE")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add instrument" })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Search instruments"), { target: { value: "testone" } });
    await waitFor(() => expect(server.calls.some((c) => c.path.startsWith("/instruments") && c.method === "GET")).toBe(true));
  });

  it("lets an Admin add an instrument and opens it", async () => {
    signedInAs("admin");
    server.on("POST /instruments", [201, ok(instrument, "Instrument Test One Industries Limited added.")]);
    renderWithClient(<InstrumentsList />);
    fireEvent.click(await screen.findByRole("button", { name: "Add instrument" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add instrument" }));
    expect(await within(dialog).findByText("Enter the name.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "Test One Industries Limited" } });
    fireEvent.change(within(dialog).getByLabelText("ISIN (optional)"), { target: { value: "bad" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add instrument" }));
    expect(await within(dialog).findByText("12 characters, e.g. INE000A01010.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("ISIN (optional)"), { target: { value: "INE000A01010" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add instrument" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/instruments/i1"));
    expect(server.calls.find((c) => c.method === "POST")!.body).toMatchObject({
      name: "Test One Industries Limited", isin: "INE000A01010", assetClass: "equity", status: "active",
      country: "IN", currency: "INR", plan: null, option: null, nseSymbol: null,
    });
  });
});

describe("Instrument page", () => {
  it("shows the details and aliases to a Viewer, without the Admin tools", async () => {
    signedInAs("viewer");
    renderWithClient(<InstrumentOverview instrumentId="i1" />);
    expect(await screen.findByRole("heading", { name: "Test One Industries Limited" })).toBeInTheDocument();
    expect(screen.getByText("INE000A01010")).toBeInTheDocument();
    expect(screen.getByText("test one industries")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit instrument" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Merge/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("New alias")).not.toBeInTheDocument();
  });

  it("lets an Admin verify an unverified instrument, sending If-Match", async () => {
    signedInAs("admin");
    server.on("GET /instruments/i1", [200, ok({ ...instrument, status: "unverified" })]);
    server.on("PUT /instruments/i1", [200, ok({ ...instrument, dataVersion: 1 }, "Instrument updated.")]);
    renderWithClient(<InstrumentOverview instrumentId="i1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Verify" }));
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Instrument updated."));
    expect(server.calls.find((c) => c.method === "PUT")!.body).toEqual({ status: "active" });
  });

  it("lets an Admin add and remove aliases", async () => {
    signedInAs("admin");
    server.on("POST /instruments/i1/aliases", [201, ok({ id: "al2" }, "Alias added.")]);
    server.on("DELETE /instruments/i1/aliases/al1", [200, ok(null, "Alias removed.")]);
    renderWithClient(<InstrumentOverview instrumentId="i1" />);
    fireEvent.change(await screen.findByLabelText("New alias"), { target: { value: "T One Ind" } });
    fireEvent.click(screen.getByRole("button", { name: "Add alias" }));
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Alias added."));
    expect(server.calls.find((c) => c.method === "POST")!.body).toEqual({ alias: "T One Ind", aliasType: "name" });
    fireEvent.click(screen.getByRole("button", { name: "Remove alias test one industries" }));
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Alias removed."));
  });

  it("merges into a chosen instrument with a reason", async () => {
    signedInAs("admin");
    const target = { ...listed, id: "i2", name: "Test Two Industries Limited", isin: "INE000B01018" };
    server.on("GET /instruments", () => [200, { ...ok([target]), meta: { page: 1, pageSize: 10, total: 1 } }]);
    server.on("POST /instruments/i1/merge", [200, ok({ ...instrument, id: "i2" }, "Instruments merged.")]);
    renderWithClient(<InstrumentOverview instrumentId="i1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Merge into…" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Find the instrument to keep"), { target: { value: "two" } });
    fireEvent.click(await within(dialog).findByRole("button", { name: /Test Two Industries Limited/ }, { timeout: 3000 }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Merge" }));
    expect(await within(dialog).findByText("Give a reason of at least 3 characters.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "same company" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Merge" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/instruments/i2"));
    expect(server.calls.find((c) => c.method === "POST")!.body).toEqual({ targetId: "i2", reason: "same company" });
  });

  it("points a merged instrument to the one it was merged into", async () => {
    signedInAs("admin");
    server.on("GET /instruments/i1", [200, ok({ ...instrument, status: "merged", mergedIntoId: "i2", mergedIntoName: "Test Two" })]);
    renderWithClient(<InstrumentOverview instrumentId="i1" />);
    expect(await screen.findByRole("link", { name: "Test Two" })).toHaveAttribute("href", "/instruments/i2");
    expect(screen.queryByRole("button", { name: "Edit instrument" })).not.toBeInTheDocument();
  });
});
