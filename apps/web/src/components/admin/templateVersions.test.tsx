import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import AdminTemplatesPage from "@/app/(intelbook)/admin/templates/page";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const first = {
  id: "v-10", version: "IB-T1.0", checksum: "a", isCurrent: true, acceptedForUpload: true,
  activatedAt: "2026-03-06T20:00:00Z", createdAt: "2026-03-06T20:00:00Z", createdByName: null,
  fromRelease: true, newColumns: [],
};
const second = {
  ...first, id: "v-11", version: "IB-T1.1", isCurrent: false, activatedAt: null, createdByName: "Boss Admin",
  fromRelease: false,
  newColumns: [
    { sheet: "Holders", header: "City", kept: false },
    { sheet: "Equity", header: "Broker Note", kept: true },
  ],
};

function signIn(permissions: string[]) {
  useAuthStore.getState().setMe({
    id: "me", email: "boss@crest.test", fullName: "Boss Admin", role: "admin", mfaEnabled: true,
    sessionId: "s1", permissions,
  });
}

function choose(text: string) {
  const file = new File([text], "IB-T1.1.json", { type: "application/json" });
  fireEvent.change(screen.getByLabelText("Choose the template spec file"), { target: { files: [file] } });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  signIn(["manage_templates"]);
  server.on("GET /template/versions", [200, ok([second, first])]);
});
afterEach(() => server.restore());

describe("Admin → Templates", () => {
  it("is not shown without the permission", () => {
    signIn([]);
    renderWithClient(<AdminTemplatesPage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("lists the versions, with what is not saved yet, and no actions on the current one", async () => {
    renderWithClient(<AdminTemplatesPage />);
    const row = (await screen.findByText("IB-T1.1")).closest("tr")!;
    expect(row).toHaveTextContent("Holders: City (not saved yet)");
    expect(row).toHaveTextContent("Equity: Broker Note (kept with the holding)");
    expect(row).toHaveTextContent("Boss Admin");
    const current = screen.getByText("Current").closest("tr")!;
    expect(current).toHaveTextContent("IB-T1.0");
    expect(within(current).queryByRole("button")).not.toBeInTheDocument();
  });

  it("adds the version in the chosen file", async () => {
    server.on("GET /template/versions", [200, ok([first])]);
    server.on("POST /template/versions", [201, ok([second, first], "IB-T1.1 added.")]);
    renderWithClient(<AdminTemplatesPage />);
    await screen.findByText("IB-T1.0");
    choose('\uFEFF{"version": "IB-T1.1"}');
    expect(await screen.findByText("IB-T1.1")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ spec: { version: "IB-T1.1" } });
  });

  it("does not send a file that is not a spec, and lists every reason for a refusal", async () => {
    renderWithClient(<AdminTemplatesPage />);
    await screen.findByText("IB-T1.0");
    choose("[1, 2]");
    expect(await screen.findByRole("alert")).toHaveTextContent("This file is not a template spec (.json).");
    expect(server.calls.some((c) => c.method === "POST")).toBe(false);

    const refused = {
      ...fail("The row limit cannot change. (and 1 more)", "SPEC_INVALID"),
      errors: [
        { code: "SPEC_INVALID", detail: "The row limit cannot change." },
        { code: "SPEC_INVALID", detail: "List holder_types cannot change." },
      ],
    };
    server.on("POST /template/versions", [422, refused]);
    choose("{}");
    expect(await screen.findByText("List holder_types cannot change.")).toBeInTheDocument();
    expect(screen.getByText("The row limit cannot change.")).toBeInTheDocument();
  });

  it("makes a version current after a confirmation", async () => {
    server.on("PUT /template/versions/v-11", [
      200, ok([{ ...second, isCurrent: true }, { ...first, isCurrent: false }], "Template version saved."),
    ]);
    renderWithClient(<AdminTemplatesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Make IB-T1.1 current" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(server.calls.some((c) => c.method === "PUT")).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: "Make current" }));
    expect(await screen.findByRole("button", { name: "Make IB-T1.0 current" })).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ isCurrent: true });
  });

  it("shows why a change was refused", async () => {
    server.on("PUT /template/versions/v-11", [409, fail("The current version is always accepted.", "IS_CURRENT")]);
    renderWithClient(<AdminTemplatesPage />);
    fireEvent.click(await screen.findByRole("button", { name: "Stop accepting IB-T1.1" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Stop accepting" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(screen.getByRole("alert")).toHaveTextContent("The current version is always accepted.");
  });
});
