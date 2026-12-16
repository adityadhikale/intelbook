import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const toasts = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toasts }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/clients/c1",
}));

import { HolderOverview } from "@/components/holders/HolderOverview";
import { HoldersSection } from "@/components/holders/HoldersSection";
import { toHolderUpdateBody } from "@/components/holders/HolderDialog";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const holder = {
  id: "h1",
  clientId: "c1",
  clientCode: "CCL-000001",
  holderCode: "RISHI",
  name: "Rishi Dummy",
  holderType: "individual",
  relation: "Self",
  panMasked: "XXXXXX234F",
  dateOfBirth: "1970-05-01",
  taxStatus: "resident",
  kycStatus: "Verified",
  notes: null,
  dataVersion: 2,
  createdAt: "2026-12-01T06:00:00Z",
  updatedAt: null,
};

const PERMS: Record<string, string[]> = {
  viewer: ["view_client_data"],
  analyst: ["view_client_data", "create_client", "edit_in_portal"],
  admin: ["view_client_data", "create_client", "edit_in_portal", "reveal_pan"],
};

function signedInAs(role: "viewer" | "analyst" | "admin") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: role === "admin",
    sessionId: "s1", permissions: PERMS[role],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /clients/c1/holders", [200, ok([holder])]);
  server.on("GET /holders/h1", [200, ok(holder)]);
});
afterEach(() => {
  server.restore();
  Object.values(toasts).forEach((fn) => fn.mockReset());
});

describe("Holders on the client page", () => {
  it("lists holders with the PAN masked, and only writers may add", async () => {
    signedInAs("viewer");
    renderWithClient(<HoldersSection clientId="c1" />);
    const row = (await screen.findByRole("link", { name: "Rishi Dummy" })).closest("tr")!;
    expect(within(row).getByText("RISHI")).toBeInTheDocument();
    expect(within(row).getByText("XXXXXX234F")).toBeInTheDocument();
    expect(within(row).getByText("Resident")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add holder" })).not.toBeInTheDocument();
  });

  it("adds a holder and shows the warnings that did not stop it", async () => {
    signedInAs("analyst");
    server.on("POST /clients/c1/holders", [
      201,
      {
        ...ok({ ...holder, id: "h2", holderCode: "RRHUF" }, "Holder RRHUF added."),
        meta: { warnings: [{ code: "W-121", detail: "The PAN's type does not match Holder Type HUF." }] },
      },
    ]);
    renderWithClient(<HoldersSection clientId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add holder" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Holder Code"), { target: { value: "rrhuf" } });
    fireEvent.change(within(dialog).getByLabelText("Holder name"), { target: { value: "RR HUF" } });
    fireEvent.change(within(dialog).getByLabelText("PAN (optional)"), { target: { value: "abcpe 1234f" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add holder" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    const sent = server.calls.find((c) => c.method === "POST")!.body as Record<string, unknown>;
    expect(sent).toMatchObject({ holderCode: "RRHUF", name: "RR HUF", holderType: "individual", pan: "ABCPE1234F" });
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Holder RRHUF added."));
    expect(toasts.warning).toHaveBeenCalledWith("The PAN's type does not match Holder Type HUF.", expect.anything());
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  });

  it("checks the PAN and code before sending", async () => {
    signedInAs("analyst");
    renderWithClient(<HoldersSection clientId="c1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add holder" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Holder Code"), { target: { value: "x" } });
    fireEvent.change(within(dialog).getByLabelText("PAN (optional)"), { target: { value: "ABC123" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add holder" }));
    expect(await within(dialog).findByText("2 to 12 letters, digits or hyphens, e.g. RISHI.")).toBeInTheDocument();
    expect(within(dialog).getByText("5 letters, 4 digits and a letter, e.g. ABCDE1234F.")).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "POST")).toBe(false);
  });
});

describe("toHolderUpdateBody", () => {
  const base = {
    holderCode: "RISHI", name: "Rishi", holderType: "huf", relation: " ", pan: "", removePan: false,
    dateOfBirth: "", taxStatus: "none", kycStatus: "", notes: "",
  };
  it("keeps the PAN unless a new one is typed or it is removed, and never sends the code", () => {
    expect(toHolderUpdateBody(base)).toEqual({
      name: "Rishi", holderType: "huf", relation: null, dateOfBirth: null, taxStatus: null,
      kycStatus: null, notes: null,
    });
    expect(toHolderUpdateBody({ ...base, pan: "ABCHE5678K" }).pan).toBe("ABCHE5678K");
    expect(toHolderUpdateBody({ ...base, removePan: true }).pan).toBeNull();
  });
});

describe("Holder page", () => {
  it("shows the masked PAN with no Reveal for an Analyst", async () => {
    signedInAs("analyst");
    renderWithClient(<HolderOverview clientId="c1" holderId="h1" />);
    expect(await screen.findByRole("heading", { name: "Rishi Dummy" })).toBeInTheDocument();
    expect(screen.getByText("XXXXXX234F")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reveal" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Edit holder" })).toBeInTheDocument();
  });

  it("lets an Admin reveal the PAN, then hide it", async () => {
    signedInAs("admin");
    server.on("POST /holders/h1/pan/reveal", [200, ok({ pan: "ABCPE1234F" }, "PAN shown.")]);
    renderWithClient(<HolderOverview clientId="c1" holderId="h1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Reveal" }));
    expect(await screen.findByText("ABCPE1234F")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Hide" }));
    expect(screen.getByText("XXXXXX234F")).toBeInTheDocument();
  });

  it("treats a holder of another client as not found", async () => {
    signedInAs("viewer");
    renderWithClient(<HolderOverview clientId="other" holderId="h1" />);
    expect(await screen.findByText("Holder not found")).toBeInTheDocument();
  });
});
