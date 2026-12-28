import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import AdminMarketDataPage from "@/app/(intelbook)/admin/market-data/page";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const never = { lastStatus: null, lastRunAt: null, lastOkAt: null, lastOkDate: null };
const state = {
  downloadsOn: true,
  sources: [
    { source: "nse", lastStatus: "failed", lastRunAt: "2026-12-24T14:05:00Z", lastOkAt: "2026-12-23T14:05:00Z", lastOkDate: "2026-12-23" },
    { source: "fbil", ...never },
  ],
  runs: [
    { id: "r1", source: "nse", forDate: "2026-12-24", startedAt: "2026-12-24T14:05:00Z", finishedAt: "2026-12-24T14:05:09Z",
      status: "failed", rowsLoaded: null, error: "The website answered 403.", startedByName: "Boss Admin" },
    { id: "r2", source: "benchmarks", forDate: null, startedAt: "2026-12-23T14:05:00Z", finishedAt: "2026-12-23T14:05:09Z",
      status: "ok", rowsLoaded: 1234, error: null, startedByName: null },
  ],
  stale: [{ instrumentId: "i1", name: "Alpha Ltd", isin: null, assetClass: "equity", lastPriceDate: null }],
};

function signIn(permissions: string[]) {
  useAuthStore.getState().setMe({
    id: "me", email: "boss@crest.test", fullName: "Boss Admin", role: "admin", mfaEnabled: true,
    sessionId: "s1", permissions,
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  signIn(["view_market_data_status", "rerun_market_data"]);
  server.on("GET /admin/market-data/runs", [200, ok(state)]);
});
afterEach(() => server.restore());

describe("Admin → Market data", () => {
  it("is not shown without the permission", () => {
    signIn([]);
    renderWithClient(<AdminMarketDataPage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("shows the sources, what has no price and why a load failed", async () => {
    renderWithClient(<AdminMarketDataPage />);
    expect(await screen.findByText("The website answered 403.")).toBeInTheDocument();
    expect(screen.getByText("Never loaded")).toBeInTheDocument();
    expect(screen.getByText("Held instruments without a recent price (1)")).toBeInTheDocument();
    expect(screen.getByText("Alpha Ltd").closest("tr")).toHaveTextContent("None");
    expect(screen.getByText("1,234").closest("tr")).toHaveTextContent("IntelBook");
  });

  it("asks for a day again and shows a refusal", async () => {
    server.on("POST /admin/market-data/runs", [422, fail("Choose a date that is not in the future.", "INVALID")]);
    renderWithClient(<AdminMarketDataPage />);
    fireEvent.change(await screen.findByLabelText("Source"), { target: { value: "bse" } });
    fireEvent.change(screen.getByLabelText("Date"), { target: { value: "2026-12-24" } });
    fireEvent.click(screen.getByRole("button", { name: "Load" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose a date that is not in the future.");
    await waitFor(() => expect(server.calls.some((c) => JSON.stringify(c).includes("bse"))).toBe(true));
  });

  it("gives an Analyst no form, and says when downloads are off", async () => {
    signIn(["view_market_data_status"]);
    const { unmount } = renderWithClient(<AdminMarketDataPage />);
    await screen.findByText("History");
    expect(screen.queryByRole("button", { name: "Load" })).not.toBeInTheDocument();
    unmount();
    signIn(["view_market_data_status", "rerun_market_data"]);
    server.on("GET /admin/market-data/runs", [200, ok({ ...state, downloadsOn: false })]);
    renderWithClient(<AdminMarketDataPage />);
    expect(await screen.findByText(/Automatic downloads are switched off/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load" })).not.toBeInTheDocument();
  });
});
