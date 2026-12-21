import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import { SnapshotTimeline } from "@/components/accounts/SnapshotTimeline";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const v = (over: Record<string, unknown>) => ({
  id: "s1", accountId: "a1", asOfDate: "2026-12-01", versionNum: 1, status: "superseded",
  source: "template", uploadId: null, supersedesId: null, editReason: null,
  investedInr: "1500", marketValueInr: "1800", lineCount: 2, committedBy: "Asha", committedAt: "2026-12-02T10:00:00Z",
  ...over,
});
const versions = [v({ id: "s2", versionNum: 2, status: "current", lineCount: 1 }), v({})];

function signedInAs(role: "analyst" | "admin") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: role === "admin",
    sessionId: "s1", permissions: [],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /accounts/a1/snapshots", [200, ok(versions)]);
});
afterEach(() => server.restore());

describe("Snapshot versions", () => {
  it("lists every version and offers Restore only to an Admin, only on an old version", async () => {
    signedInAs("analyst");
    const { unmount } = renderWithClient(<SnapshotTimeline accountId="a1" />);
    expect(await screen.findByLabelText("View 01-Dec-2026 v2")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Restore/ })).not.toBeInTheDocument();
    unmount();
    signedInAs("admin");
    renderWithClient(<SnapshotTimeline accountId="a1" />);
    expect(await screen.findByRole("button", { name: "Restore 01-Dec-2026 v1" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Restore 01-Dec-2026 v2" })).not.toBeInTheDocument();
  });

  it("compares two ticked versions, older first", async () => {
    signedInAs("analyst");
    let params: unknown;
    server.on("GET /snapshots/diff", (config) => {
      params = config.params;
      return [200, ok({
        from: versions[1], to: versions[0],
        rows: [{
          rowKey: "i1:0", instrumentId: "i1", instrumentName: "Alpha Ltd", isin: null, changeType: "changed",
          changedFields: ["quantity"], before: { quantity: "10" }, after: { quantity: "12" },
        }],
      })];
    });
    renderWithClient(<SnapshotTimeline accountId="a1" />);
    const compare = await screen.findByRole("button", { name: "Compare selected" });
    expect(compare).toBeDisabled();
    fireEvent.click(screen.getByLabelText("Compare 01-Dec-2026 v2"));
    fireEvent.click(screen.getByLabelText("Compare 01-Dec-2026 v1"));
    fireEvent.click(compare);
    expect(await screen.findByText("Quantity: 10 → 12")).toBeInTheDocument();
    expect(params).toEqual({ from: "s1", to: "s2" });
  });

  it("restores with a reason and shows the server's refusal", async () => {
    signedInAs("admin");
    server.on("POST /snapshots/s1/restore", [409, fail("This version is already the current one.")]);
    renderWithClient(<SnapshotTimeline accountId="a1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Restore 01-Dec-2026 v1" }));
    const confirm = await screen.findByRole("button", { name: "Restore version" });
    expect(confirm).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "wrong commit" } });
    fireEvent.click(confirm);
    expect(await screen.findByText("This version is already the current one.")).toBeInTheDocument();
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/snapshots/s1/restore")?.body).toEqual({ reason: "wrong commit" }),
    );
  });
});
