import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { HoldingsSection } from "@/components/accounts/HoldingsSection";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const snap = (over: Record<string, unknown> = {}) => ({
  id: "s1", accountId: "a1", asOfDate: "2026-12-01", versionNum: 1, status: "current", source: "template",
  uploadId: null, supersedesId: null, editReason: null, investedInr: "1000", marketValueInr: "1200",
  lineCount: 1, committedBy: "Asha", committedAt: "2026-12-02T10:00:00Z", ...over,
});
const line = (over: Record<string, unknown> = {}) => ({
  id: "l1", instrumentId: "i1", instrumentName: "Alpha Ltd", isin: "INE000A01010", assetClass: "equity",
  sourceSheet: "Equity", quantity: "10.00000000", avgCost: "100.00000000", currency: "INR", fxRate: "1.000000",
  investedInr: "1000.0000", investedNative: "1000.0000", marketValueInr: "1200.0000",
  marketValueNative: "1200.0000", unrealisedPnlInr: "200.0000", isAdvised: true, ...over,
});
const edited = { ...snap({ id: "s2", versionNum: 2 }), lineId: "l2" };

function signedInAs(role: "analyst" | "viewer") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false, sessionId: "s1",
    permissions: role === "analyst" ? ["view_client_data", "edit_in_portal"] : ["view_client_data"],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /accounts/a1/snapshots", [200, ok([snap()])]);
  server.on("GET /snapshots/s1", [200, ok({ ...snap(), lines: [line()] })]);
});
afterEach(() => server.restore());
const sent = (method: string, path: string) => server.calls.filter((c) => c.method === method && c.path === path);

describe("Holdings of an account", () => {
  it("shows the current lines to a Viewer without any way to change them", async () => {
    signedInAs("viewer");
    renderWithClient(<HoldingsSection accountId="a1" advised />);
    expect(await screen.findByText("Alpha Ltd")).toBeInTheDocument();
    expect(screen.getByText(/as of 01-Dec-2026 · version 1/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add holding|Edit|Remove/ })).not.toBeInTheDocument();
  });

  it("edits a line: only changed fields go, with the reason", async () => {
    signedInAs("analyst");
    server.on("PATCH /holding-lines/l1", [200, ok(edited)]);
    renderWithClient(<HoldingsSection accountId="a1" advised />);
    fireEvent.click(await screen.findByRole("button", { name: "Edit Alpha Ltd" }));
    fireEvent.change(screen.getByLabelText(/^Quantity/), { target: { value: "12" } });
    fireEvent.change(screen.getByLabelText(/^Market value/), { target: { value: "1,500" } });
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "Statement" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Enter numbers such as 125.5, with no commas.")).toBeInTheDocument();
    expect(sent("PATCH", "/holding-lines/l1")).toHaveLength(0);
    fireEvent.change(screen.getByLabelText(/^Market value/), { target: { value: "1500" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(sent("PATCH", "/holding-lines/l1")).toHaveLength(1));
    expect(sent("PATCH", "/holding-lines/l1")[0].body).toEqual({
      quantity: "12", marketValue: "1500", reason: "Statement",
    });
    // A foreign line also shows the FX rate; an INR line does not.
    expect(screen.queryByLabelText(/^FX rate/)).not.toBeInTheDocument();
  });

  it("removes a line with a reason and shows the server's refusal when the version is stale", async () => {
    signedInAs("analyst");
    server.on("DELETE /holding-lines/l1", [409, fail("This version of the holdings was replaced. Reload the page and try again.")]);
    renderWithClient(<HoldingsSection accountId="a1" advised />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove Alpha Ltd" }));
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Give a reason of at least 3 characters.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Sold" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    expect(await screen.findByText(/This version of the holdings was replaced/)).toBeInTheDocument();
    expect(sent("DELETE", "/holding-lines/l1")[0].body).toEqual({ reason: "Sold" });
  });

  it("adds a holding after searching for the instrument; a foreign amount needs a rate", async () => {
    signedInAs("analyst");
    server.on("GET /instruments", [200, ok([{ id: "i9", name: "Beta Ltd", isin: "INE000B01011" }])]);
    server.on("POST /accounts/a1/holding-lines", [201, ok(edited)]);
    renderWithClient(<HoldingsSection accountId="a1" advised={false} />);
    fireEvent.click(await screen.findByRole("button", { name: "Add holding" }));
    fireEvent.change(screen.getByLabelText(/^Find instrument/), { target: { value: "Beta" } });
    await screen.findByRole("option", { name: "Beta Ltd (INE000B01011)" });
    fireEvent.change(screen.getByLabelText(/^Instrument$|^Instrument \*/), { target: { value: "i9" } });
    fireEvent.change(screen.getByLabelText(/^Quantity/), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText(/^Market value/), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText(/^Currency/), { target: { value: "usd" } });
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Missing" } });
    fireEvent.click(screen.getByRole("button", { name: "Add holding" }));
    expect(await screen.findByText("A foreign amount needs an FX rate.")).toBeInTheDocument();
    expect(sent("POST", "/accounts/a1/holding-lines")).toHaveLength(0);
    fireEvent.change(screen.getByLabelText(/^FX rate/), { target: { value: "83.5" } });
    fireEvent.click(screen.getByRole("button", { name: "Add holding" }));
    await waitFor(() => expect(sent("POST", "/accounts/a1/holding-lines")).toHaveLength(1));
    expect(sent("POST", "/accounts/a1/holding-lines")[0].body).toEqual({
      instrumentId: "i9", quantity: "3", marketValue: "10", currency: "USD", isAdvised: false,
      reason: "Missing", fxRate: "83.5",
    });
  });
});
