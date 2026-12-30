import { fireEvent, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/clients/c1/performance",
  useSearchParams: () => new URLSearchParams(""),
}));

import { PerformanceView } from "@/components/performance/PerformanceView";
import { excess, periodLabel, returnText } from "@/lib/performance";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const ret = (period: string, value: string | null, net: string | null = null, benchmark: string | null = null) => ({
  period, value, net, benchmark, xirr: value === null ? null : "3.0000", quality: value === null ? "insufficient" : "estimated",
  start: value === null ? null : "2026-10-31", end: value === null ? null : "2026-11-30",
  partial: false, largeFlow: false, estimatedFlows: false,
});

const performance = {
  clientId: "c1", asOfDate: "2026-11-30", benchmarkId: "b1", benchmarkName: "Nifty 500 TRI",
  benchmarkLoaded: true, updating: false, accountsWithoutFeeTerms: ["ACC-2"],
  accountsWithEstimatedFlows: ["ACC-1"], accountsWaitingForHoldings: [], periods: ["1M", "3M"],
  rows: [
    { level: "client", key: "c1", label: "Dummy Family", isAdvised: true,
      returns: [ret("1M", "2.5000", "2.2000", "1.0000"), ret("3M", null)] },
    { level: "account", key: "a1", label: "ACC-1", isAdvised: true, returns: [ret("1M", "10.0000", "9.7000")] },
    { level: "holder", key: "h1", label: "Return Holder", isAdvised: true, returns: [ret("1M", "2.5000")] },
  ],
  history: [],
};

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role: "viewer", mfaEnabled: false,
    sessionId: "s1", permissions: ["view_client_data"],
  });
  server.on("GET /clients/c1/performance", [200, ok(performance)]);
  server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family" })]);
});
afterEach(() => server.restore());

describe("returns as text", () => {
  it("shows a sign, a dash for nothing and the quarter", () => {
    expect([returnText("2.5000"), returnText("-1.2"), returnText("0.0000"), returnText(null)]).toEqual([
      "+2.5%", "-1.2%", "0%", "—",
    ]);
    expect(excess("2.2", "1")).toBeCloseTo(1.2);
    expect(excess(null, "1")).toBeNull();
    expect(periodLabel("FY2026-27-Q1")).toBe("FY2026-27 Q1");
  });
});

describe("PerformanceView", () => {
  it("shows the client's returns, what is missing, and the breakdown on either basis", async () => {
    renderWithClient(<PerformanceView clientId="c1" />);
    const whole = await screen.findByRole("region", { name: "Whole client" });
    const month = within(whole).getByRole("row", { name: /1 month/ });
    expect(month).toHaveTextContent("+2.5%+2.2%+3%+1%+1.2 pts");
    expect(within(whole).getByRole("row", { name: /3 months/ })).toHaveTextContent("—————");
    expect(screen.getByText(/no CREST fee is entered for ACC-2/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "CREST fee" })).not.toBeInTheDocument();

    const breakdown = screen.getByRole("region", { name: "Breakdown" });
    expect(within(breakdown).getByRole("row", { name: /ACC-1/ })).toHaveTextContent("+10%");
    fireEvent.click(within(breakdown).getByRole("button", { name: "After CREST fee" }));
    expect(within(breakdown).getByRole("row", { name: /ACC-1/ })).toHaveTextContent("+9.7%");
    fireEvent.click(within(breakdown).getByRole("button", { name: "Holders" }));
    expect(within(breakdown).getByRole("row", { name: /Return Holder/ })).toBeInTheDocument();

    server.on("GET /clients/c1/performance", (config) => [200, ok(
      config.params?.level === "asset_class"
        ? { ...performance, rows: [{ level: "asset_class", key: "equity", label: "equity", isAdvised: true,
            returns: [ret("1M", "4.0000")],
            currency: "USD", nativeReturns: [ret("1M", "6.0000")] }] }
        : performance,
    )]);
    fireEvent.click(within(breakdown).getByRole("button", { name: "Asset classes" }));
    expect(await within(breakdown).findByRole("row", { name: /Equity/ })).toHaveTextContent("+4%");
    expect(within(breakdown).queryByRole("button", { name: "After CREST fee" })).not.toBeInTheDocument();
    expect(within(breakdown).getByRole("row", { name: /In USD/ })).toHaveTextContent("+6%");
  });
});
