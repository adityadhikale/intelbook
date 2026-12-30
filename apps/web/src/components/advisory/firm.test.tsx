import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AdvisoryView } from "@/components/advisory/AdvisoryView";
import { FirmAdvisory } from "@/components/advisory/FirmAdvisory";
import { PlanActualTable } from "@/components/advisory/PlanActual";
import { ViewsTab } from "@/components/advisory/ViewsTab";
import { ClientAdvisory } from "@/components/clients/ClientAdvisory";
import { InstrumentHolders } from "@/components/instruments/InstrumentHolders";
import type { PlanActualLineOut, PlanActualOut } from "@/api/generated/model";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const nav = vi.hoisted(() => ({ query: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  usePathname: () => "/advisory",
  useSearchParams: () => new URLSearchParams(nav.query),
}));

const firmView = (over: Record<string, unknown> = {}) => ({
  id: "f1", instrumentId: "i1", instrumentName: "Alpha Ltd", isin: "INE000A01010", sector: "Banks", assetClass: "equity",
  currency: "INR", view: "buy", conviction: "high", targetPrice: "120.0000", latestPrice: "100.00000000",
  latestPriceDate: "2026-12-29", rationale: "Good value", tags: ["Quality"], effectiveFrom: "2026-12-01",
  expiresOn: "2026-12-15", isExpired: true, isCurrent: true, isRemoved: false, supersededBy: null,
  createdByName: "Asha Analyst", createdAt: "2026-12-01T05:00:00Z", ...over,
});
const line = (over: Partial<PlanActualLineOut> = {}): PlanActualLineOut => ({
  lineId: "l1", productId: null, productName: null, assetClass: "equity", holderName: null, accountCode: null,
  lineType: "new_money", lineStatus: "planned", basis: "added", targetAmount: "1000.0000", targetPct: null,
  actualAmount: "400.0000", actualPct: null, gapAmount: "600.0000", heldValue: "1500.0000", heldPct: "75.00",
  state: "partly", deployByDate: "2026-12-10", deploymentTimeline: null, overdue: true, overlaps: false,
  sharedScope: false, costUnknown: false, lateAccounts: [{ accountCode: "ACC-2", firstDate: "2026-12-01" }], ...over,
});
const compared = (lines: PlanActualLineOut[]): PlanActualOut => ({
  planId: "p1", planName: "FY27", planDate: "2026-11-15", versionNum: 1, status: "active", asOfDate: "2026-12-31",
  planDateAhead: false, advisedTotal: "2000.0000", notCoveredValue: "0.0000", lines,
  counts: { lines: lines.length, reached: 0, partly: 1, notStarted: 0, over: 0, unknown: 0, overdue: 1 },
});

function signedInAs(role: "analyst" | "viewer") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false, sessionId: "s1",
    permissions: ["view_client_data", "view_advisory", ...(role === "analyst" ? ["write_advisory"] : [])],
  });
}

let server: FakeApi;
beforeEach(() => {
  nav.query = "";
  nav.replace.mockClear();
  signedInAs("analyst");
  server = fakeApi();
  server.on("GET /views/firm", [200, ok([firmView()])]);
});
afterEach(() => server.restore());
const sent = (method: string, path: string) => server.calls.filter((c) => c.method === method && c.path === path);

describe("Firm views", () => {
  it("shows the views with the way to the target, filters them, and lets a Viewer only read", async () => {
    signedInAs("viewer");
    renderWithClient(<FirmAdvisory />);
    const row = (await screen.findByRole("link", { name: "Alpha Ltd" })).closest("tr")!;
    expect(within(row).getByText("INR 120")).toBeInTheDocument();
    expect(within(row).getByText("+20% from 100")).toBeInTheDocument();
    expect(within(row).getByText(/15-Dec-2026 \(expired\)/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add view|Change view|Remove view/ })).not.toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Find in firm views"), { target: { value: "quality" } });
    expect(screen.getByRole("link", { name: "Alpha Ltd" })).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Show view"), { target: { value: "sell" } });
    expect(screen.getByText("No firm view matches.")).toBeInTheDocument();
  });

  it("changes a view with only what changed, sends tags as a list, and adds one", async () => {
    server.on("PUT /views/firm/f1", [200, ok(firmView({ id: "f2" }))]);
    server.on("GET /instruments", [200, ok([{ id: "i9", name: "Beta Ltd", isin: null }])]);
    server.on("POST /views/firm", [409, fail("There is already a firm view on that instrument.")]);
    renderWithClient(<FirmAdvisory />);
    fireEvent.click(await screen.findByRole("button", { name: "Change view on Alpha Ltd" }));
    fireEvent.change(screen.getByLabelText("Conviction"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText(/^Tags/), { target: { value: "Quality, Banks ," } });
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "Re-rated" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(sent("PUT", "/views/firm/f1")).toHaveLength(1));
    expect(sent("PUT", "/views/firm/f1")[0].body).toEqual({ conviction: null, tags: ["Quality", "Banks"], expiresOn: null, reason: "Re-rated" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Add view" }));
    const dialog = screen.getByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add view" }));
    expect(within(dialog).getByText("Search and choose the instrument.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText(/^Find instrument/), { target: { value: "Beta" } });
    await within(dialog).findByRole("option", { name: "Beta Ltd" });
    expect(within(dialog).getByLabelText(/^Instrument/)).toHaveValue(""); // nothing is chosen by itself
    fireEvent.change(within(dialog).getByLabelText(/^Instrument/), { target: { value: "i9" } });
    // Another search drops the choice, so a view never lands on an instrument out of sight.
    fireEvent.change(within(dialog).getByLabelText(/^Find instrument/), { target: { value: "Bet" } });
    await within(dialog).findByRole("option", { name: "Beta Ltd" });
    expect(within(dialog).getByLabelText(/^Instrument/)).toHaveValue("");
    fireEvent.change(within(dialog).getByLabelText(/^Instrument/), { target: { value: "i9" } });
    fireEvent.change(within(dialog).getByLabelText("Target price"), { target: { value: " 1,299.5 " } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add view" }));
    expect(await within(dialog).findByText(/already a firm view/)).toBeInTheDocument();
    expect(sent("POST", "/views/firm")[0].body).toEqual({ instrumentId: "i9", view: "buy", targetPrice: "1299.5" });
  });
});

describe("Boards of all clients", () => {
  it("puts every client's actions in columns by status and filters the overdue ones", async () => {
    nav.query = "tab=actions";
    const item = (over: Record<string, unknown>) => ({
      id: "a1", title: "Sell Alpha", clientId: "c1", clientCode: "CL-1", clientName: "Dummy Family", status: "in_progress",
      priority: "high", ownerName: "Asha", dueDate: "2026-01-05", timing: null, overdue: true, ...over,
    });
    server.on("GET /firm/action-items", [200, ok([item({}), item({ id: "a2", title: "Buy Beta", status: "done", overdue: false })])]);
    renderWithClient(<FirmAdvisory />);
    const moving = await screen.findByRole("region", { name: "In progress" });
    expect(within(moving).getByRole("link", { name: "Sell Alpha" })).toHaveAttribute("href", "/clients/c1/advisory?tab=actions");
    expect(within(moving).getByText("Overdue: 05-Jan-2026")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Done" })).getByText("Buy Beta")).toBeInTheDocument();
    fireEvent.click(screen.getByLabelText(/^Overdue only/));
    expect(screen.queryByText("Buy Beta")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("tab", { name: "Data requests" }));
    expect(nav.replace).toHaveBeenCalledWith("/advisory?tab=requests");
  });

  it("shows what clients hold together, and says when no limit is set", async () => {
    nav.query = "tab=concentration";
    const firm = {
      asOfDate: "2026-12-31", basis: "Advised holdings.", clients: 2, instruments: 1, grossValue: "1100.0000",
      positions: [{ instrumentId: "i1", name: "Alpha Ltd", isin: null, assetClass: "equity", sector: "Banks", fundHouse: null,
        value: "1100.0000", weightPct: "100.00", clients: 2, accounts: 3 }],
      sectors: [{ name: "Banks", value: "1100.0000", weightPct: "100.00" }], fundHouses: [], fundsWithoutHouse: 0,
      limits: { stockPct: null, sectorPct: null, fundHousePct: null }, breaches: [] as unknown[],
    };
    server.on("GET /firm/concentration", [200, ok(firm)]);
    const first = renderWithClient(<FirmAdvisory />);
    expect(await screen.findByText(/No limit is set/)).toBeInTheDocument();
    expect(within(screen.getByRole("table", { name: "Held across clients" })).getByText("₹1,100")).toBeInTheDocument();
    first.unmount();
    server.on("GET /firm/concentration", [200, ok({
      ...firm, limits: { ...firm.limits, stockPct: "25.00" },
      breaches: [{ clientId: "c1", clientCode: "CL-1", clientName: "Dummy Family", kind: "stock", name: "Alpha Ltd", weightPct: "70.00", limitPct: "25.00" }],
    })]);
    renderWithClient(<FirmAdvisory />);
    const over = await screen.findByRole("table", { name: "Clients above a limit" });
    expect(within(over).getByRole("link", { name: "Dummy Family" })).toHaveAttribute("href", "/clients/c1/consolidated");
    expect(within(over).getByText("70%")).toBeInTheDocument();
  });
});

describe("Plan against actual", () => {
  it("shows what was added, what is still to go, and what the figures rest on", () => {
    renderWithClient(<PlanActualTable plan={compared([line(), line({
      lineId: "l2", assetClass: "bond", lineType: "hold", basis: "held", targetAmount: "100.0000", targetPct: "10.000000",
      actualAmount: "150.0000", actualPct: "12.50", gapAmount: "-50.0000", state: "over", deployByDate: null, overdue: false, lateAccounts: [],
    }), line({ lineId: "l3", assetClass: "aif", targetAmount: null, targetPct: "5.000000", actualAmount: null, actualPct: "1.00", gapAmount: null })])} />);
    const [, first, second, third] = screen.getAllByRole("row");
    expect(within(first).getByText("Added since 15-Nov-2026")).toBeInTheDocument();
    expect(within(first).getByText("₹400")).toBeInTheDocument();
    expect(within(first).getByText("₹600")).toBeInTheDocument();
    expect(within(first).getByText(/first recorded after the plan date: ACC-2 \(01-Dec-2026\)/)).toBeInTheDocument();
    expect(within(first).getByText("10-Dec-2026 (overdue)")).toBeInTheDocument();
    expect(within(second).getByText("₹150 · 12.5%")).toBeInTheDocument();
    expect(within(second).getByText("Total held · Share of advised holdings")).toBeInTheDocument();
    // A target % of new money is still a share of all holdings, not what was added.
    expect(within(third).getByText("Share of advised holdings")).toBeInTheDocument();
    expect(within(third).queryByText(/Added since/)).not.toBeInTheDocument();
    expect(within(second).getByText("₹50 over")).toBeInTheDocument();
    expect(within(second).getByText("Over target")).toBeInTheDocument();
  });

  it("is on the client overview beside the open actions and requests", async () => {
    server.on("GET /clients/c1/plans-vs-actual", [200, ok([compared([line()])])]);
    server.on("GET /clients/c1/action-items", [200, ok([
      { id: "a1", title: "No date", status: "not_started", dueDate: null, timing: null },
      { id: "a2", title: "Due first", status: "in_progress", dueDate: "2026-01-05", timing: null },
      { id: "a3", title: "Finished", status: "done", dueDate: null, timing: null },
    ])]);
    server.on("GET /clients/c1/data-requests", [500, fail("boom")]);
    renderWithClient(<ClientAdvisory clientId="c1" />);
    expect(await screen.findByText("0 of 1 reached, 1 overdue")).toBeInTheDocument();
    const open = screen.getByRole("region", { name: "Open actions" });
    expect((await within(open).findAllByRole("listitem")).map((x) => x.textContent)).toEqual([
      "Due firstOverdue: 05-Jan-2026", "No dateNo due date",
    ]);
    expect(await within(screen.getByRole("region", { name: "Data still needed" })).findByText("Could not be loaded.")).toBeInTheDocument();
  });
});

describe("Client advisory page", () => {
  it("opens the tab in the address, shows the board, and a record's status history", async () => {
    nav.query = "tab=actions";
    signedInAs("viewer");
    server.on("GET /clients/c1/action-items", [200, ok([{ id: "a1", title: "Sell Alpha", status: "in_progress", dueDate: null, timing: "Q1", ownerName: null, priority: null, reviewNoteId: null }])]);
    server.on("GET /clients/c1/review-notes", [200, ok([])]);
    server.on("GET /clients/c1/action-items/a1/history", [200, ok([
      { at: "2026-12-02T05:00:00Z", byName: "Asha", event: "update", fromStatus: "not_started", toStatus: "in_progress", fromUpload: true, reason: null, lines: [], version: null, planDate: null },
      { at: "2026-12-01T05:00:00Z", byName: "Asha", event: "create", fromStatus: null, toStatus: "not_started", fromUpload: false, reason: null, lines: [], version: null, planDate: null },
    ])]);
    renderWithClient(<AdvisoryView clientId="c1" />);
    fireEvent.click(await screen.findByLabelText("Show as a board"));
    const column = await screen.findByRole("region", { name: "In progress" });
    expect(within(column).queryByRole("button", { name: /Edit|Archive/ })).not.toBeInTheDocument();
    fireEvent.click(within(column).getByRole("button", { name: "History of Sell Alpha" }));
    expect(await screen.findByText("Not started → In progress")).toBeInTheDocument();
    expect(screen.getByText("Added as Not started")).toBeInTheDocument();
    expect(screen.getByText(/by upload/)).toBeInTheDocument();
  });

  it("shows the client view beside the firm view", async () => {
    server.on("GET /clients/c1/client-views", [200, ok([])]);
    server.on("GET /clients/c1/views", [200, ok([{
      instrumentId: "i1", instrumentName: "Alpha Ltd", isin: null, assetClass: "equity", view: "sell", source: "client",
      clientView: "sell", firmView: "buy", firmConviction: "high", firmViewExpired: false, differs: true,
      heldValue: "200.0000", effectiveFrom: "2026-12-01", rationale: null,
    }])]);
    renderWithClient(<ViewsTab clientId="c1" canWrite={false} />);
    const table = await screen.findByRole("table", { name: "In force on each holding" });
    expect(within(table).getByText("Differs from the firm")).toBeInTheDocument();
    expect(within(table).getByText("Buy")).toBeInTheDocument();
    expect(within(table).getByText("(high conviction)")).toBeInTheDocument();
  });
});

describe("Who holds an instrument", () => {
  it("lists the clients with the firm view", async () => {
    server.on("GET /instruments/i1/holders", [200, ok({
      asOfDate: "2026-12-31", clients: 1, quantity: "10.0000", value: "700.0000",
      holders: [{ clientId: "c1", clientCode: "CL-1", clientName: "Dummy Family", holderName: "Test Holder", accountId: "x",
        accountCode: "ACC-1", advised: false, quantity: "10.0000", value: "700.0000", invested: null, holdingsDate: "2026-12-01" }],
    })]);
    renderWithClient(<InstrumentHolders instrumentId="i1" />);
    expect(await screen.findByRole("link", { name: "Dummy Family" })).toHaveAttribute("href", "/clients/c1");
    expect(screen.getByText("Outside advice")).toBeInTheDocument();
    expect(screen.getByText("1 client · 10 units · ₹700")).toBeInTheDocument();
    expect(await screen.findByText("Target INR 120")).toBeInTheDocument();
  });
});
