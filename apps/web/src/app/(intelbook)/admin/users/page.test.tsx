import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import AdminUsersPage from "@/app/(intelbook)/admin/users/page";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const base = {
  isActive: true,
  mfaEnabled: false,
  invitePending: false,
  invitedAt: null,
  lastLoginAt: "2026-03-06T20:00:00Z",
  locked: false,
  createdAt: "2026-01-01T00:00:00Z",
  deletable: false,
};
const admin = { ...base, id: "me", email: "boss@crest.test", fullName: "Boss Admin", role: "admin", mfaEnabled: true };
const analyst = { ...base, id: "u2", email: "asha@crest.test", fullName: "Asha Analyst", role: "analyst" };
const pending = { ...base, id: "u3", email: "new@crest.test", fullName: "New Viewer", role: "viewer", invitePending: true, lastLoginAt: null, deletable: true };

function signedInAs(role: "admin" | "viewer") {
  const permissions = role === "admin" ? ["manage_users", "view_client_data"] : ["view_client_data"];
  useAuthStore.getState().setMe({
    id: "me", email: "boss@crest.test", fullName: "Boss Admin", role, mfaEnabled: true,
    sessionId: "s1", permissions,
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /admin/users", [200, ok([admin, analyst, pending])]);
});
afterEach(() => server.restore());

describe("Admin → Users", () => {
  it("is not shown without the manage_users permission", () => {
    signedInAs("viewer");
    renderWithClient(<AdminUsersPage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("lists users with text status labels and marks the current user", async () => {
    signedInAs("admin");
    renderWithClient(<AdminUsersPage />);
    const row = (await screen.findByText("Asha Analyst")).closest("tr")!;
    expect(within(row).getByText("Active")).toBeInTheDocument();
    expect(within(row).getByText("07-Mar-2026 01:30")).toBeInTheDocument();
    const pendingRow = screen.getByText("New Viewer").closest("tr")!;
    expect(within(pendingRow).getByText("Invite pending")).toBeInTheDocument();
    expect(screen.getByText("(you)")).toBeInTheDocument();
  });

  it("confirms before deactivating, then calls the API", async () => {
    signedInAs("admin");
    server.on("PUT /admin/users/u2", [200, ok({ ...analyst, isActive: false }, "User updated.")]);
    renderWithClient(<AdminUsersPage />);
    fireEvent.pointerDown(await screen.findByRole("button", { name: "Actions for Asha Analyst" }), { button: 0 });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Deactivate" }));
    expect(await screen.findByText("Deactivate Asha Analyst?")).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "PUT")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Deactivate" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ isActive: false }),
    );
  });

  it("offers permanent delete only where the API allows it", async () => {
    signedInAs("admin");
    renderWithClient(<AdminUsersPage />);
    fireEvent.pointerDown(await screen.findByRole("button", { name: "Actions for Asha Analyst" }), { button: 0 });
    expect(await screen.findByRole("menuitem", { name: "Deactivate" })).toBeInTheDocument();
    expect(screen.queryByRole("menuitem", { name: "Delete permanently" })).not.toBeInTheDocument();
  });

  it("deletes only after the email is typed", async () => {
    signedInAs("admin");
    server.on("POST /admin/users/u3/delete", [200, ok(null, "User deleted.")]);
    renderWithClient(<AdminUsersPage />);
    fireEvent.pointerDown(await screen.findByRole("button", { name: "Actions for New Viewer" }), { button: 0 });
    fireEvent.click(await screen.findByRole("menuitem", { name: "Delete permanently" }));
    expect(await screen.findByText("Delete New Viewer permanently?")).toBeInTheDocument();
    const confirm = screen.getByRole("button", { name: "Delete permanently" });
    expect(confirm).toBeDisabled();
    const field = screen.getByLabelText("Type new@crest.test to confirm");
    fireEvent.change(field, { target: { value: "new@crest" } });
    expect(confirm).toBeDisabled();
    fireEvent.change(field, { target: { value: "NEW@crest.test " } });
    expect(confirm).toBeEnabled();
    fireEvent.click(confirm);
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ confirmEmail: "NEW@crest.test " }),
    );
  });
});
