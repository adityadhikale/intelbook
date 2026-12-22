import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { AdvisoryView } from "@/components/advisory/AdvisoryView";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const STAMP = { createdAt: "2026-12-01T05:00:00Z", updatedAt: null, fromUpload: false };
const note = {
  id: "n1", theme: "Rebalance debt", scope: null, observation: "Too much cash", direction: null,
  priority: "high", meetingDate: "2026-12-01", nextReviewDate: null, status: "open", ...STAMP,
};
const action = {
  id: "a1", title: "Move to liquid fund", detail: null, reviewNoteId: "n1", ownerUserId: "u1",
  ownerText: null, ownerName: "Asha Analyst", timing: null, dueDate: "2026-12-20", priority: null,
  status: "not_started", completedAt: null, ...STAMP,
};
const plan = (over: Record<string, unknown> = {}) => ({
  id: "p1", planName: "FY27 Plan", planDate: "2026-12-01", versionNum: 2, status: "active",
  notes: "Revised", ...STAMP,
  lines: [{
    id: "l1", productId: null, productName: null, assetClass: "equity", holderId: "h1", holderCode: "H-1",
    accountId: null, accountCode: null, targetAmountInr: null, targetPct: "55.000000",
    expectedReturnPct: "12.000000", lineType: "rebalance", deploymentTimeline: "Q1",
    deployByDate: null, status: "planned", notes: "keep me",
  }],
  ...over,
});

function signedInAs(role: "analyst" | "viewer") {
  const permissions =
    role === "analyst"
      ? ["view_client_data", "view_advisory", "write_advisory", "view_reconciliation_notes"]
      : ["view_client_data", "view_advisory"];
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false, sessionId: "s1", permissions,
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /clients/c1", [200, ok({ id: "c1", name: "Dummy Family Office" })]);
  server.on("GET /clients/c1/review-notes", [200, ok([note])]);
  server.on("GET /clients/c1/action-items", [200, ok([action])]);
  server.on("GET /clients/c1/data-requests", [200, ok([])]);
  server.on("GET /clients/c1/allocation-plans", [200, ok([plan()])]);
  server.on("GET /clients/c1/reconciliation-notes", [200, ok([])]);
  server.on("GET /accounts", [200, ok([])]);
  server.on("GET /clients/c1/accounts", [200, ok([])]);
  server.on("GET /products", [200, ok([{ id: "pr1", name: "CREST Value Fund" }])]);
});
afterEach(() => server.restore());

const call = (method: string, path: string) => server.calls.filter((c) => c.method === method && c.path === path);

describe("Advisory page", () => {
  it("lets an Analyst add, edit and archive a review note", async () => {
    signedInAs("analyst");
    server.on("POST /clients/c1/review-notes", [201, ok(note)]);
    server.on("PUT /clients/c1/review-notes/n1", [200, ok(note)]);
    server.on("DELETE /clients/c1/review-notes/n1", [200, ok(null)]);
    renderWithClient(<AdvisoryView clientId="c1" />);
    expect(await screen.findByText("Rebalance debt")).toBeInTheDocument();
    expect(screen.getByText("Too much cash")).toBeInTheDocument();

    // Add: only what was filled is sent; the theme is required.
    fireEvent.click(screen.getByRole("button", { name: "Add review note" }));
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText("This is required.")).toBeInTheDocument();
    expect(call("POST", "/clients/c1/review-notes")).toHaveLength(0);
    fireEvent.change(screen.getByLabelText(/^Theme/), { target: { value: "Insurance cover" } });
    fireEvent.change(screen.getByLabelText("Priority"), { target: { value: "low" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    await waitFor(() => expect(call("POST", "/clients/c1/review-notes")).toHaveLength(1));
    expect(call("POST", "/clients/c1/review-notes")[0].body).toEqual({
      theme: "Insurance cover", status: "open", priority: "low",
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Edit: a reason is needed, and only the changed field goes; a cleared field goes as null.
    fireEvent.click(screen.getByRole("button", { name: "Edit Rebalance debt" }));
    fireEvent.change(screen.getByLabelText(/^Status/), { target: { value: "discussed" } });
    fireEvent.change(screen.getByLabelText("Priority"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Give a reason of at least 3 characters.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "Met today" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(call("PUT", "/clients/c1/review-notes/n1")).toHaveLength(1));
    expect(call("PUT", "/clients/c1/review-notes/n1")[0].body).toEqual({
      status: "discussed", priority: null, reason: "Met today",
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    // Archive: a reason is needed.
    fireEvent.click(screen.getByRole("button", { name: "Archive Rebalance debt" }));
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Give a reason of at least 3 characters.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "No longer needed" } });
    fireEvent.click(screen.getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(call("DELETE", "/clients/c1/review-notes/n1")).toHaveLength(1));
    expect(call("DELETE", "/clients/c1/review-notes/n1")[0].body).toEqual({ reason: "No longer needed" });
  }, 20_000); // a long flow: three dialogs in turn

  it("shows the server's reason when a save is refused, and keeps the form open", async () => {
    signedInAs("analyst");
    server.on("POST /clients/c1/review-notes", [400, fail("That is not allowed.")]);
    renderWithClient(<AdvisoryView clientId="c1" />);
    await screen.findByText("Rebalance debt");
    fireEvent.click(screen.getByRole("button", { name: "Add review note" }));
    fireEvent.change(screen.getByLabelText(/^Theme/), { target: { value: "X" } });
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText("That is not allowed.")).toBeInTheDocument();
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("gives a Viewer the lists without any way to change them, and no reconciliation notes", async () => {
    signedInAs("viewer");
    renderWithClient(<AdvisoryView clientId="c1" />);
    expect(await screen.findByText("Rebalance debt")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add / })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit / })).not.toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Reconciliation notes" })).not.toBeInTheDocument();
    expect(screen.getByText(/You can read advisory content/)).toBeInTheDocument();
    expect(call("GET", "/clients/c1/reconciliation-notes")).toHaveLength(0);
  });

  it("moves between tabs with the arrow keys, and an owner typed over a user clears the user", async () => {
    signedInAs("analyst");
    server.on("PUT /clients/c1/action-items/a1", [200, ok(action)]);
    renderWithClient(<AdvisoryView clientId="c1" />);
    const first = await screen.findByRole("tab", { name: "Review notes" });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(await screen.findByText("Move to liquid fund")).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Action plan" })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByText("Asha Analyst")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Edit Move to liquid fund" }));
    fireEvent.change(screen.getByLabelText("Owner"), { target: { value: "Outside CA" } });
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "New owner" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(call("PUT", "/clients/c1/action-items/a1")).toHaveLength(1));
    expect(call("PUT", "/clients/c1/action-items/a1")[0].body).toEqual({
      ownerText: "Outside CA", ownerUserId: null, reason: "New owner",
    });
  });

  it("shows plans with their lines, edits them as a new version and keeps what the form does not show", async () => {
    signedInAs("analyst");
    server.on("PUT /clients/c1/allocation-plans/p1", [200, ok(plan())]);
    server.on("POST /clients/c1/allocation-plans", [201, ok(plan())]);
    renderWithClient(<AdvisoryView clientId="c1" />);
    fireEvent.click(await screen.findByRole("tab", { name: "Allocation plans" }));
    const card = await screen.findByRole("article", { name: "FY27 Plan version 2" });
    expect(within(card).getByText("Equity")).toBeInTheDocument();
    expect(within(card).getByText("55%")).toBeInTheDocument();
    expect(within(card).getByText("H-1")).toBeInTheDocument();

    fireEvent.click(screen.getByLabelText("Show earlier versions"));
    await waitFor(() =>
      expect(server.calls.some((c) => c.path === "/clients/c1/allocation-plans")).toBe(true),
    );

    fireEvent.click(await screen.findByRole("button", { name: "Edit plan FY27 Plan" }));
    fireEvent.change(screen.getByLabelText("Line 1 target %"), { target: { value: "50" } });
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "Cut equity" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(call("PUT", "/clients/c1/allocation-plans/p1")).toHaveLength(1));
    expect(call("PUT", "/clients/c1/allocation-plans/p1")[0].body).toEqual({
      status: "active", notes: "Revised", reason: "Cut equity",
      lines: [{
        assetClass: "equity", targetPct: "50", expectedReturnPct: "12", lineType: "rebalance",
        status: "planned", holderId: "h1", accountId: null, deploymentTimeline: "Q1",
        deployByDate: null, notes: "keep me",
      }],
    });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });
});
