import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ replace: vi.fn(), query: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: nav.replace }),
  usePathname: () => "/clients/c1",
  useSearchParams: () => new URLSearchParams(nav.query),
}));

import { ConsolidatedView } from "@/components/portfolio/ConsolidatedView";
import { PortfolioPanel } from "@/components/portfolio/PortfolioPanel";
import { costUnknown, percent, rupees, shareOf, signedRupees, validDate } from "@/lib/portfolio";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const totals = (value: string, invested: string, pnl: string, roc: string | null, lines = 1, without = 0) => ({
  value, invested, unrealisedPnl: pnl, returnOnCostPct: roc, lines, linesWithoutCost: without,
});
const none = totals("0.0000", "0.0000", "0.0000", null, 0);
const row = (key: string | null, label: string, advised: ReturnType<typeof totals>, memo = none) => ({
  key, label, advised, memo,
});

const valuation = {
  clientId: "c1", asOfDate: "2026-12-31", method: "entered", dataQuality: "exact", currency: "INR",
  pricing: { lines: 4, pricedLines: 0, staleLines: 0, linesToCheck: 0, latestPriceDate: null },
  advised: totals("1920.0000", "1720.0000", "200.0000", "11.63", 2, 1),
  memo: totals("1300.0000", "1440.0000", "-140.0000", "-9.72", 2),
  accounts: [
    {
      accountId: "a1", accountCode: "ACC-1", label: null, accountType: "demat", holderId: "h1",
      holderName: "Folio Holder", sleeve: "Core", isAdvised: true, asOfDate: "2026-12-01", versionNum: 1,
      ageDays: 30, stale: false, hasData: true,
      advised: totals("1200.0000", "1000.0000", "200.0000", "20.00"), memo: none,
    },
    {
      accountId: "a2", accountCode: "ACC-2", label: null, accountType: "pms", holderId: "h1",
      holderName: "Folio Holder", sleeve: null, isAdvised: false, asOfDate: "2026-10-01", versionNum: 2,
      ageDays: 91, stale: true, hasData: true, advised: none,
      memo: totals("1300.0000", "1440.0000", "-140.0000", "-9.72", 2),
    },
    {
      accountId: "a3", accountCode: "ACC-3", label: null, accountType: "fd", holderId: "h1",
      holderName: "Folio Holder", sleeve: "Core", isAdvised: true, asOfDate: null, versionNum: null,
      ageDays: null, stale: null, hasData: false, advised: none, memo: none,
    },
  ],
  byHolder: [row("h1", "Folio Holder", totals("1920.0000", "1720.0000", "200.0000", "11.63", 2), totals("1300.0000", "1440.0000", "-140.0000", "-9.72", 2))],
  bySleeve: [row("Core", "Core", totals("1920.0000", "1720.0000", "200.0000", "11.63", 2)), row(null, "No sleeve", none)],
  byAssetClass: [row("equity", "equity", totals("1920.0000", "1720.0000", "200.0000", "11.63", 2))],
  accountsWithoutData: ["ACC-3"],
};

const position = (over: Record<string, unknown>) => ({
  instrumentId: "i1", name: "Alpha Ltd", isin: null, assetClass: "equity", sector: "Textiles",
  quantity: "16.0000", value: "1920.0000", invested: "1720.0000", unrealisedPnl: "200.0000",
  returnOnCostPct: "11.63", linesWithoutCost: 0, accountCount: 2, costDiffersForHolder: true,
  priceDate: null, priceStale: false, priceToCheck: false,
  accounts: [
    { accountId: "a1", accountCode: "ACC-1", holderId: "h1", quantity: "10.0000", avgCost: "100.0000", value: "1200.0000", invested: "1000.0000" },
    { accountId: "a3", accountCode: "ACC-3", holderId: "h1", quantity: "6.0000", avgCost: null, value: "720.0000", invested: null },
  ],
  ...over,
});

const consolidated = {
  clientId: "c1", asOfDate: "2026-12-31", method: "entered", dataQuality: "exact", currency: "INR",
  pricing: { lines: 4, pricedLines: 0, staleLines: 0, linesToCheck: 0, latestPriceDate: null },
  advisedTotal: "1920.0000",
  positions: [position({})],
  overlaps: [position({})],
  memo: [position({ instrumentId: "i2", name: "Beta Ltd", costDiffersForHolder: false, accountCount: 1, value: "800.0000", accounts: [] })],
  concentration: {
    basis: "Advised holdings with a positive value, without cash and payables.", grossValue: "1920.0000",
    top10Pct: "100.00", top10: [{ instrumentId: "i1", name: "Alpha Ltd", value: "1920.0000", weightPct: "100.00" }],
    largestStock: { name: "Alpha Ltd", weightPct: "100.00" },
    sectors: [{ sector: "Textiles", value: "1920.0000", weightPct: "100.00" }], singleAmcPct: "34.56", singleAmcName: "Test House",
    fundHouses: [{ name: "Test House", value: "663.5520", weightPct: "34.56" }], fundsWithoutHouse: 1,
    breaches: [{ kind: "stock", name: "Alpha Ltd", weightPct: "100.00", limitPct: "25.00" }],
  },
};

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role: "viewer", mfaEnabled: false,
    sessionId: "s1", permissions: ["view_client_data"],
  });
});
afterEach(() => {
  server.restore();
  nav.replace.mockReset();
  nav.query = "";
});

describe("display helpers", () => {
  it("formats rupees, signed amounts and percentages without calculating on money", () => {
    expect(rupees("1234567.5000")).toBe("₹12,34,568");
    expect(rupees("-1200")).toBe("-₹1,200");
    expect(rupees("-0.0001")).toBe("₹0");
    expect(rupees(null)).toBe("—");
    expect(signedRupees("200")).toBe("+₹200");
    expect(signedRupees("-140")).toBe("-₹140");
    expect(signedRupees("0")).toBe("₹0");
    expect(percent("11.63")).toBe("11.63%");
    expect(percent(null)).toBe("—");
    expect(shareOf("25", "100")).toBe(25);
    expect(shareOf("1", "0")).toBeNull();
    expect(validDate("2026-12-31")).toBe("2026-12-31");
    expect(validDate("31-12-2026")).toBeUndefined();
    expect(validDate(null)).toBeUndefined();
    expect(validDate("2026-02-30")).toBeUndefined(); // the right shape, not a day
    expect(validDate("2026-13-45")).toBeUndefined();
    expect(percent("-0.01", 1)).toBe("0%");
    expect(costUnknown("0.0000", 1)).toBe(true);
    expect(costUnknown("0.0000", 0)).toBe(false);
    expect(costUnknown("500", 1)).toBe(false);
  });
});

describe("Portfolio panel", () => {
  it("shows the advised figures, the memo note, breakdowns and each account's date", async () => {
    server.on("GET /clients/c1/valuation", [200, ok(valuation)]);
    renderWithClient(<PortfolioPanel clientId="c1" />);
    await screen.findByText("+₹200"); // the key figures arrive after the first render
    const kpis = screen.getByRole("region", { name: "Key figures" });
    expect(within(kpis).getByText("₹1,920")).toBeInTheDocument();
    expect(within(kpis).getByText("₹1,720")).toBeInTheDocument();
    expect(within(kpis).getByText("+₹200")).toBeInTheDocument();
    expect(within(kpis).getByText("11.63%")).toBeInTheDocument();
    expect(within(kpis).getAllByText("As of 31-Dec-2026")).toHaveLength(4);
    expect(screen.getByText(/Outside CREST advice \(memo\): ₹1,300/)).toBeInTheDocument();
    expect(screen.getByText(/1 advised line has no invested amount/)).toBeInTheDocument();
    const sleeve = screen.getByRole("region", { name: "By sleeve" });
    expect(within(sleeve).getByText("Core")).toBeInTheDocument();
    expect(within(sleeve).getByText("100%")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "By asset class" })).getByText("Equity")).toBeInTheDocument();
    const accounts = screen.getByRole("region", { name: "Account values" });
    expect(within(accounts).getByRole("link", { name: "ACC-1" })).toHaveAttribute("href", "/clients/c1/accounts/a1");
    expect(within(accounts).getByText("Stale · 91 days")).toBeInTheDocument();
    expect(within(accounts).getAllByText("Not advised")).toHaveLength(1);
    expect(within(accounts).getByText("No data")).toBeInTheDocument();
    expect(screen.getByText(/No holdings loaded on this date for: ACC-3/)).toBeInTheDocument();
  });

  it("says so when there are no holdings, and when the figures cannot be loaded", async () => {
    const empty = { ...valuation, advised: none, memo: none, accounts: [], accountsWithoutData: [] };
    server.on("GET /clients/c1/valuation", [200, ok(empty)]);
    const first = renderWithClient(<PortfolioPanel clientId="c1" />);
    expect((await screen.findAllByText("No holdings yet")).length).toBe(4);
    first.unmount();
    server.on("GET /clients/c1/valuation", [500, fail("boom")]);
    renderWithClient(<PortfolioPanel clientId="c1" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("could not be loaded");
  });

  it("asks for the date in the address and changes it there", async () => {
    nav.query = "date=2026-11-01";
    const sent: unknown[] = [];
    server.on("GET /clients/c1/valuation", (config) => {
      sent.push(config.params);
      return [200, ok({ ...valuation, asOfDate: "2026-11-01" })];
    });
    renderWithClient(<PortfolioPanel clientId="c1" />);
    await waitFor(() => expect(sent).toEqual([{ date: "2026-11-01" }]));
    fireEvent.change(screen.getByLabelText("As of"), { target: { value: "2026-12-15" } });
    expect(nav.replace).toHaveBeenCalledWith("/clients/c1?date=2026-12-15");
    fireEvent.click(screen.getByRole("button", { name: "Today" }));
    expect(nav.replace).toHaveBeenLastCalledWith("/clients/c1");
  });
});

describe("Consolidated holdings", () => {
  it("shows concentration, positions with their accounts, overlaps and memo", async () => {
    server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family Office" })]);
    server.on("GET /clients/c1/consolidated", [200, ok(consolidated)]);
    renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText(/advised total ₹1,920/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Consolidated holdings" })).toBeInTheDocument();
    const conc = screen.getByRole("region", { name: "Concentration" });
    expect(within(conc).getByText("Top 10 holdings")).toBeInTheDocument();
    expect(within(conc).getAllByText("100%").length).toBeGreaterThan(0);
    expect(within(conc).getAllByText("Test House")).toHaveLength(2); // the tile and the table
    expect(within(conc).getAllByText("34.6%")).toHaveLength(2);
    expect(within(conc).getByText(/1 fund has no fund house recorded/)).toBeInTheDocument();
    expect(within(within(conc).getByRole("list", { name: "Above a limit" })).getByRole("listitem"))
      .toHaveTextContent("Single stock: Alpha Ltd 100% is above the limit of 25%");
    expect(within(conc).getByText("Textiles")).toBeInTheDocument();

    const advised = screen.getByRole("region", { name: "Advised holdings" });
    expect(within(advised).getByText("Cost differs")).toBeInTheDocument();
    expect(within(advised).queryByText("ACC-1")).not.toBeInTheDocument();
    fireEvent.click(within(advised).getByRole("button", { name: "Show accounts of Alpha Ltd" }));
    expect(within(advised).getByText("ACC-1")).toBeInTheDocument();
    expect(within(advised).getByText("Avg cost 100")).toBeInTheDocument();
    expect(within(advised).getByText("No cost")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Held in more than one account" })).getByText("Alpha Ltd")).toBeInTheDocument();
    expect(within(screen.getByRole("region", { name: "Outside CREST advice (memo)" })).getByText("Beta Ltd")).toBeInTheDocument();
  });

  it("says so when there are no holdings, and when the client or holdings cannot be loaded", async () => {
    server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family Office" })]);
    server.on("GET /clients/c1/consolidated", [200, ok({ ...consolidated, positions: [], overlaps: [], memo: [], advisedTotal: "0.0000" })]);
    const first = renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText(/No holdings on this date/)).toBeInTheDocument();
    first.unmount();
    server.on("GET /clients/c1/consolidated", [404, fail("Client not found.")]);
    const second = renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText("Client not found")).toBeInTheDocument();
    second.unmount();
    server.on("GET /clients/c1/consolidated", [500, fail("boom")]);
    renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText("Holdings could not be loaded")).toBeInTheDocument();
  });

  it("keeps the date control when the date is refused, and says why", async () => {
    server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family Office" })]);
    server.on("GET /clients/c1/consolidated", [422, fail("Invalid date")]);
    renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText("That date is not valid")).toBeInTheDocument();
    expect(screen.getByLabelText("As of")).toBeInTheDocument();
  });

  it("shows no P&L for a position with no cost, and no share for a payable", async () => {
    const payable = position({
      instrumentId: "i9", name: "Fee payable", assetClass: "payable", value: "-50.0000", invested: "0.0000",
      unrealisedPnl: "0.0000", returnOnCostPct: null, linesWithoutCost: 1, accountCount: 1,
      costDiffersForHolder: false, accounts: [],
    });
    server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family Office" })]);
    server.on("GET /clients/c1/consolidated", [200, ok({ ...consolidated, positions: [position({}), payable] })]);
    renderWithClient(<ConsolidatedView clientId="c1" />);
    const advised = await screen.findByRole("region", { name: "Advised holdings" });
    const line = within(advised).getByText("Fee payable").closest("tr")!;
    expect(within(line).getAllByText("—").length).toBe(2); // share and P&L
  });
});

describe("how values were found", () => {
  it("says so on the overview when no holding has a price", async () => {
    server.on("GET /clients/c1/valuation", [200, ok(valuation)]);
    renderWithClient(<PortfolioPanel clientId="c1" />);
    expect(await screen.findByText(/Values are as entered/)).toBeInTheDocument();
  });

  it("marks old prices and possible splits on the consolidated page", async () => {
    const pricing = { lines: 4, pricedLines: 3, staleLines: 1, linesToCheck: 1, latestPriceDate: "2026-12-30" };
    server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy" })]);
    server.on("GET /clients/c1/consolidated", [200, ok({
      ...consolidated, method: "marked", pricing, overlaps: [], memo: [],
      positions: [
        position({ priceDate: "2026-12-01", priceStale: true }),
        position({ instrumentId: "i9", name: "Gamma Ltd", priceToCheck: true }),
      ],
    })]);
    renderWithClient(<ConsolidatedView clientId="c1" />);
    expect(await screen.findByText(/3 of 4 holdings \(advised and memo\) at market prices/)).toBeInTheDocument();
    const held = within(screen.getByRole("region", { name: "Advised holdings" }));
    expect(held.getByText("Gamma Ltd").closest("tr")).toHaveTextContent("Check for split or bonus");
    expect(held.getByText("Alpha Ltd").closest("tr")).toHaveTextContent("Price of 01-Dec-2026");
    expect(screen.getByText(/1 holding kept at the entered value/)).toBeInTheDocument();
  });
});
