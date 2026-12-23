import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import AdminRestorePage from "@/app/(intelbook)/admin/restore/page";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const holder = {
  entityType: "holder", id: "h-1", label: "Rishi Dummy (RISHI)", clientId: "c-1", clientCode: "CCL-000001",
  clientName: "Dummy Family", clientDeleted: true, deletedAt: "2026-03-06T20:00:00Z",
  deletedByName: "Boss Admin", deletedReason: "Entered twice",
};
const product = {
  ...holder, entityType: "product", id: "p-1", label: "Dummy Fund", clientId: null, clientCode: null,
  clientName: null, clientDeleted: false, deletedByName: null, deletedReason: null,
};

function signIn(permissions: string[]) {
  useAuthStore.getState().setMe({
    id: "me", email: "boss@crest.test", fullName: "Boss Admin", role: "admin", mfaEnabled: true,
    sessionId: "s1", permissions,
  });
}

let server: FakeApi;
let rows: unknown[];
let total: number;
let asked: Record<string, unknown>[];
beforeEach(() => {
  rows = [holder, product];
  total = 2;
  asked = [];
  server = fakeApi();
  signIn(["restore_items"]);
  server.on("GET /admin/deleted", (config) => {
    asked.push({ ...config.params });
    return [200, { ...ok(rows), meta: { page: 1, pageSize: 50, total } }];
  });
});
afterEach(() => server.restore());

async function openHolder() {
  fireEvent.click(await screen.findByRole("button", { name: "Restore Holder Rishi Dummy (RISHI)" }));
  return screen.findByRole("alertdialog");
}

describe("Admin → Restore", () => {
  it("is not shown without the permission", () => {
    signIn([]);
    renderWithClient(<AdminRestorePage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("lists what was deleted, when, by whom and why", async () => {
    renderWithClient(<AdminRestorePage />);
    const row = (await screen.findByText("Rishi Dummy (RISHI)")).closest("tr")!;
    expect(row).toHaveTextContent("CCL-000001 Dummy Family (client deleted)");
    expect(row).toHaveTextContent("07-Mar-2026 01:30");
    expect(within(row).getByText("Boss Admin")).toBeInTheDocument();
    expect(within(row).getByText("Entered twice")).toBeInTheDocument();
    expect(screen.getByText("2 records · Page 1 of 1")).toBeInTheDocument();
  });

  it("restores with a reason and loads the list again", async () => {
    server.on("POST /admin/restore", () => {
      rows = [product];
      total = 1;
      return [200, ok(null, "Holder restored.")];
    });
    renderWithClient(<AdminRestorePage />);
    const dialog = await openHolder();
    const button = within(dialog).getByRole("button", { name: "Restore" });
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "  a " } });
    expect(button).toBeDisabled();
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: " By mistake " } });
    fireEvent.click(button);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
      entityType: "holder", id: "h-1", reason: "By mistake",
    });
    await waitFor(() => expect(screen.queryByText("Rishi Dummy (RISHI)")).not.toBeInTheDocument());
  });

  it("says why a restore is refused and keeps the dialog open", async () => {
    const why = "The client Dummy Family (CCL-000001) is deleted. Restore it first.";
    server.on("POST /admin/restore", [409, fail(why, "PARENT_DELETED")]);
    renderWithClient(<AdminRestorePage />);
    const dialog = await openHolder();
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "By mistake" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(why);
    expect(within(dialog).getByLabelText("Reason")).toHaveValue("By mistake");
    await waitFor(() => expect(asked).toHaveLength(2)); // the list is asked again
  });

  it("steps back when the last record of a later page is restored", async () => {
    total = 51;
    rows = [holder];
    server.on("POST /admin/restore", () => {
      total = 50;
      return [200, ok(null, "Holder restored.")];
    });
    renderWithClient(<AdminRestorePage />);
    fireEvent.click(await screen.findByRole("button", { name: "Next" }));
    await waitFor(() => expect(asked.at(-1)).toMatchObject({ page: 2 }));
    const dialog = await openHolder();
    fireEvent.change(within(dialog).getByLabelText("Reason"), { target: { value: "By mistake" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Restore" }));
    expect(await screen.findByText("50 records · Page 1 of 1")).toBeInTheDocument();
  });
});
