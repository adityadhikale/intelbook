import { screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import DashboardPage from "./page";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const dashboard = {
  asOfDate: "2026-12-15", advisedAum: "4000.00", advisedInvested: "3500.00", activeClients: 2,
  byAssetClass: [{ key: "equity", value: "3000.00" }, { key: "cash", value: "1000.00" }],
  byProduct: [{ productId: "p1", name: "Dummy PMS", value: "2000.00", clients: 1 }],
  returns: [], returnsAsOf: null, returnsComputedAt: null, accountsWithoutFeeTerms: 2,
  accountsWaitingForHoldings: [], history: [], topMovers: { up: [], down: [] },
  benchmarkName: "Nifty 500 TRI", staleCount: 1,
  staleAccounts: [{ clientId: "c1", clientCode: "C-1", clientName: "Dummy Family", accountId: "a1",
    accountCode: "ACC-1", asOfDate: "2026-09-30", ageDays: 76 }],
  actionsDue: [], uploadsAwaitingReview: 3,
};

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /firm/dashboard", [200, ok(dashboard)]);
});
afterEach(() => server.restore());

describe("DashboardPage", () => {
  it("shows the firm's assets and what needs attention", async () => {
    renderWithClient(<DashboardPage />);
    expect(screen.getByRole("heading", { name: "Firm Home" })).toBeInTheDocument();
    const classes = await screen.findByRole("region", { name: "Assets by class" });
    expect(within(classes).getByRole("row", { name: /Equity/ })).toHaveTextContent("75.0%");
    expect(screen.getByRole("link", { name: "Dummy PMS" })).toHaveAttribute("href", "/products/p1");
    expect(screen.getByRole("link", { name: "Uploads awaiting review: 3" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /ACC-1/ })).toBeInTheDocument();
    expect(screen.getByText(/Not worked out yet/)).toBeInTheDocument();
    expect(screen.queryByText(/Instruments to verify/)).not.toBeInTheDocument();
  });
});
