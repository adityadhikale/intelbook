import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import AdminAuditLogPage from "@/app/(intelbook)/admin/audit-log/page";
import AdminSettingsPage from "@/app/(intelbook)/admin/settings/page";
import { downloadAuditCsv, fieldChanges, readable } from "@/lib/audit";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const base = {
  group: "Uploads and accounts", description: "What it does", editable: true, note: null,
  min: 1, max: 365, decimals: 0, updatedByName: null, updatedAt: null,
};
const stale = { ...base, key: "stale_account_days", label: "Account is stale after", unit: "days", value: 35, default: 35 };
const pms = {
  ...base, key: "pms_tieout_tolerance_pct", label: "PMS tie-out tolerance", group: "Upload checks", unit: "%",
  value: 0.75, default: 0.5, min: 0, max: 1000, decimals: 2,
  updatedByName: "Boss Admin", updatedAt: "2026-03-06T20:00:00Z",
};
const locked = {
  ...base, key: "client_access_restriction_enabled", label: "Limit users to chosen clients", unit: "",
  value: false, default: false, editable: false, note: "Not in use yet: every user can see every client.",
  min: null, max: null,
};

const entry = {
  id: 7, eventTime: "2026-03-06T20:00:00Z", eventType: "SETTINGS_CHANGE", entityType: "setting",
  entityId: null, userId: "me", userName: "Boss Admin", clientId: null, clientCode: null, batchId: null,
  reason: null, before: { stale_account_days: 35 }, after: { stale_account_days: 40 },
  ipAddress: "10.0.0.1", userAgent: "Test", requestId: "r1", sessionId: "s1",
};
const clientEntry = {
  ...entry, id: 6, eventType: "CREATE", entityType: "client", entityId: "c-1", userId: "gone", userName: null,
  clientCode: "CCL-000001", before: null, after: { name: "Dummy Family" },
};

function signIn(permissions: string[]) {
  useAuthStore.getState().setMe({
    id: "me", email: "boss@crest.test", fullName: "Boss Admin", role: "admin", mfaEnabled: true,
    sessionId: "s1", permissions,
  });
}

let server: FakeApi;
let asked: Record<string, unknown>[];
beforeEach(() => {
  asked = [];
  server = fakeApi();
  signIn(["manage_settings", "view_audit_log", "manage_users"]);
  server.on("GET /admin/settings", [200, ok([pms, stale, locked])]);
  server.on("GET /admin/users", [200, ok([])]);
  server.on("GET /admin/audit-log/options", [200, ok({ eventTypes: ["CREATE"], entityTypes: ["client"] })]);
  server.on("GET /admin/audit-log", (config) => {
    asked.push(Object.fromEntries(Object.entries(config.params ?? {}).filter(([, v]) => v !== undefined)));
    return [200, { ...ok([entry, clientEntry]), meta: { page: 1, pageSize: 50, total: 120 } }];
  });
});
afterEach(() => server.restore());

describe("Admin → Settings", () => {
  it("is not shown without the permission", () => {
    signIn([]);
    renderWithClient(<AdminSettingsPage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("shows who changed a value, and locks what is not in use", async () => {
    renderWithClient(<AdminSettingsPage />);
    expect(await screen.findByLabelText("PMS tie-out tolerance")).toHaveValue("0.75");
    expect(screen.getByText("Changed by Boss Admin, 07-Mar-2026 01:30")).toBeInTheDocument();
    expect(screen.getByText("Not in use yet: every user can see every client.")).toBeInTheDocument();
    expect(screen.queryByLabelText("Limit users to chosen clients")).not.toBeInTheDocument();
  });

  it("checks the value, then sends only what changed", async () => {
    server.on("PUT /admin/settings", [200, ok([pms, { ...stale, value: 40 }, locked], "Settings saved.")]);
    renderWithClient(<AdminSettingsPage />);
    const input = await screen.findByLabelText("Account is stale after");
    fireEvent.change(input, { target: { value: "400" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Enter 1 to 365.");
    expect(screen.getByRole("button", { name: "Save 1 change" })).toBeDisabled();
    fireEvent.change(input, { target: { value: "40.5" } });
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a whole number.");
    fireEvent.change(input, { target: { value: "35" } });
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled(); // back to the saved value
    fireEvent.change(input, { target: { value: "40" } });
    fireEvent.click(screen.getByRole("button", { name: "Save 1 change" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ values: { stale_account_days: 40 } }),
    );
    await waitFor(() => expect(screen.getByRole("button", { name: "Save" })).toBeDisabled());
    expect(input).toHaveValue("40");
  });

  it("keeps what was typed and shows the reason when the API refuses", async () => {
    server.on("PUT /admin/settings", [403, fail("Sign in again with your MFA code to do this.", "MFA_REQUIRED")]);
    renderWithClient(<AdminSettingsPage />);
    const input = await screen.findByLabelText("Account is stale after");
    fireEvent.change(input, { target: { value: "40" } });
    fireEvent.click(screen.getByRole("button", { name: "Save 1 change" }));
    expect(await screen.findByText("Sign in again with your MFA code to do this.")).toBeInTheDocument();
    expect(input).toHaveValue("40");
  });
});

describe("Admin → Audit log", () => {
  it("lists events and names a deleted user", async () => {
    renderWithClient(<AdminAuditLogPage />);
    const row = (await screen.findByText("CCL-000001")).closest("tr")!;
    expect(within(row).getByText("Create")).toBeInTheDocument();
    expect(within(row).getByText("Deleted user")).toBeInTheDocument();
    expect(screen.getByText("120 events · Page 1 of 3")).toBeInTheDocument();
  });

  it("shows what changed, and finds every event of a record", async () => {
    renderWithClient(<AdminAuditLogPage />);
    fireEvent.click((await screen.findAllByRole("button", { name: /^Details of/ }))[0]);
    const dialog = await screen.findByRole("dialog");
    const change = within(dialog).getByText("Stale account days").closest("tr")!;
    expect(change).toHaveTextContent("Stale account days3540");
    fireEvent.click(within(dialog).getByRole("button", { name: "Close" }));

    fireEvent.click(screen.getAllByRole("button", { name: /^Details of/ })[1]);
    fireEvent.click(await screen.findByRole("button", { name: "All events of this record" }));
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ entity_id: "c-1", page: 1 }));
    expect(screen.getByText("Showing one record: Client c-1")).toBeInTheDocument();

    fireEvent.click((await screen.findAllByRole("button", { name: /^Details of/ }))[1]);
    fireEvent.click(await screen.findByRole("button", { name: "All events by this user" }));
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ user_id: "gone" }));
    expect(asked.at(-1)).not.toHaveProperty("entity_id");
    expect(screen.getByText("Showing a deleted user: gone")).toBeInTheDocument();
  });

  it("goes back to the first page on a new filter and refuses reversed dates", async () => {
    renderWithClient(<AdminAuditLogPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Next" }));
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ page: 2 }));
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2026-03-07" } });
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ page: 1, date_from: "2026-03-07" }));
    const before = asked.length;
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "2026-03-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The start date is after the end date.");
    expect(screen.getByRole("button", { name: "Export CSV" })).toBeDisabled();
    fireEvent.change(screen.getByLabelText("To date"), { target: { value: "0002-03-07" } }); // half typed
    expect(screen.getByRole("status")).toHaveTextContent("Enter a full date");
    await new Promise((resolve) => setTimeout(resolve, 100)); // requests are sent asynchronously
    expect(asked).toHaveLength(before);
  });

  it("passes on the server's message when an export is refused", async () => {
    const body = JSON.stringify(fail("This export has 60,000 rows; the most is 50,000.", "EXPORT_TOO_LARGE"));
    server.on("GET /admin/audit-log/export", [400, new Blob([body], { type: "application/json" })]);
    await expect(downloadAuditCsv({})).rejects.toThrow("This export has 60,000 rows; the most is 50,000.");
  });

  it("downloads the file under the current filters", async () => {
    URL.createObjectURL = vi.fn(() => "blob:x");
    URL.revokeObjectURL = vi.fn();
    const sent = vi.fn();
    server.on("GET /admin/audit-log/export", (config) => {
      sent(config.params);
      return [200, new Blob(["a"])];
    });
    renderWithClient(<AdminAuditLogPage />);
    await screen.findByText("CCL-000001");
    fireEvent.change(screen.getByLabelText("From date"), { target: { value: "2026-03-07" } });
    await waitFor(() => expect(screen.getByRole("button", { name: "Export CSV" })).toBeEnabled());
    fireEvent.click(screen.getByRole("button", { name: "Export CSV" }));
    await waitFor(() => expect(sent).toHaveBeenCalledWith(expect.objectContaining({ date_from: "2026-03-07" })));
    expect(sent.mock.calls[0][0]).not.toHaveProperty("page");
  });
});

describe("audit helpers", () => {
  it("reads codes as words and puts changed fields first", () => {
    expect(readable("MFA_RESET")).toBe("MFA reset");
    expect(fieldChanges({ a: 1, b: 2 }, { a: 1, b: 3 }).map((c) => [c.field, c.changed])).toEqual([
      ["b", true], ["a", false],
    ]);
  });
});
