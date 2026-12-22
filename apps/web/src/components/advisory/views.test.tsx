import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { ViewsTab } from "@/components/advisory/ViewsTab";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const row = (over: Record<string, unknown> = {}) => ({
  id: "v1", instrumentId: "i1", instrumentName: "Alpha Ltd", isin: "INE000A01010", view: "accumulate",
  rationale: "Good compounder", effectiveFrom: "2026-12-01", supersededBy: null, isCurrent: true,
  isRemoved: false, fromUpload: false, createdAt: "2026-12-01T05:00:00Z", updatedAt: null, ...over,
});

function signedInAs(role: "analyst" | "viewer") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false, sessionId: "s1",
    permissions: role === "analyst" ? ["view_advisory", "write_advisory"] : ["view_advisory"],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /clients/c1/client-views", [200, ok([row()])]);
});
afterEach(() => server.restore());
const sent = (method: string, path: string) => server.calls.filter((c) => c.method === method && c.path === path);

describe("Client views", () => {
  it("shows the views to a Viewer without any way to change them", async () => {
    signedInAs("viewer");
    renderWithClient(<ViewsTab clientId="c1" canWrite={false} />);
    expect(await screen.findByText("Alpha Ltd")).toBeInTheDocument();
    expect(screen.getByText("Accumulate")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Add view|Change view|Remove view/ })).not.toBeInTheDocument();
  });

  it("replaces a view with only what changed and a reason, and removes one with a reason", async () => {
    signedInAs("analyst");
    server.on("PUT /clients/c1/client-views/v1", [200, ok(row({ id: "v2", view: "reduce" }))]);
    server.on("DELETE /clients/c1/client-views/v1", [200, ok(null)]);
    renderWithClient(<ViewsTab clientId="c1" canWrite />);
    fireEvent.click(await screen.findByRole("button", { name: "Change view on Alpha Ltd" }));
    fireEvent.change(screen.getByLabelText(/^View/), { target: { value: "reduce" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Give a reason of at least 3 characters.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Reason for the change/), { target: { value: "Re-rated" } });
    fireEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(sent("PUT", "/clients/c1/client-views/v1")).toHaveLength(1));
    expect(sent("PUT", "/clients/c1/client-views/v1")[0].body).toEqual({ view: "reduce", reason: "Re-rated" });
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: "Remove view on Alpha Ltd" }));
    fireEvent.change(screen.getByLabelText(/^Reason/), { target: { value: "Back to firm view" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(sent("DELETE", "/clients/c1/client-views/v1")).toHaveLength(1));
    expect(sent("DELETE", "/clients/c1/client-views/v1")[0].body).toEqual({ reason: "Back to firm view" });
  });

  it("adds a view after searching, shows history, and keeps the form open when refused", async () => {
    signedInAs("analyst");
    server.on("GET /instruments", [200, ok([{ id: "i9", name: "Beta Ltd", isin: "INE000B01011" }])]);
    server.on("POST /clients/c1/client-views", [409, fail("This client already has a view on that instrument. Replace it instead.")]);
    renderWithClient(<ViewsTab clientId="c1" canWrite />);
    fireEvent.click(await screen.findByLabelText("Show earlier views"));
    await waitFor(() => expect(sent("GET", "/clients/c1/client-views").length).toBeGreaterThan(1));
    fireEvent.click(await screen.findByRole("button", { name: "Add view" }));
    fireEvent.click(screen.getByRole("button", { name: "Add view" })); // nothing chosen yet
    expect(await screen.findByText("Search and choose the instrument.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/^Find instrument/), { target: { value: "Beta" } });
    await screen.findByRole("option", { name: "Beta Ltd (INE000B01011)" });
    fireEvent.change(screen.getByLabelText(/^Instrument/), { target: { value: "i9" } });
    fireEvent.click(screen.getByRole("button", { name: "Add view" }));
    expect(await screen.findByText(/already has a view on that instrument/)).toBeInTheDocument();
    expect(sent("POST", "/clients/c1/client-views")[0].body).toEqual({ instrumentId: "i9", view: "buy" });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });
});
