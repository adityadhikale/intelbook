import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ push: vi.fn(), query: "" }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
  usePathname: () => "/clients",
  useSearchParams: () => new URLSearchParams(nav.query),
}));

import ClientsPage from "@/app/(intelbook)/clients/page";
import { ClientOverview } from "@/components/clients/ClientOverview";
import { todayInIndia, toCreateBody } from "@/components/clients/NewClientDialog";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const client = {
  id: "c1",
  clientCode: "CCL-000001",
  name: "Dummy Family Office",
  clientType: "family",
  status: "active",
  onboardingDate: "2026-04-01",
  relationshipManager: { id: "u2", fullName: "Asha Analyst" },
  riskProfile: "balanced",
  notes: null,
  businessLines: [
    { businessLine: "ria", category: "non_individual" },
    { businessLine: "pms", category: "nri" },
    { businessLine: "outer_pms", category: null },
  ],
  dataVersion: 0,
  createdAt: "2026-04-01T06:00:00Z",
  updatedAt: null,
};

function signedInAs(role: "analyst" | "viewer") {
  const permissions = role === "analyst" ? ["view_client_data", "create_client"] : ["view_client_data"];
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false,
    sessionId: "s1", permissions,
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /clients", [200, { ...ok([client]), meta: { page: 1, pageSize: 25, total: 1 } }]);
  server.on("GET /clients/relationship-managers", [200, ok([{ id: "u2", fullName: "Asha Analyst" }])]);
});
afterEach(() => {
  server.restore();
  nav.push.mockReset();
  nav.query = "";
});

describe("Clients list", () => {
  it("shows clients with their business lines and Client ID", async () => {
    signedInAs("viewer");
    renderWithClient(<ClientsPage />);
    const row = (await screen.findByRole("link", { name: "Dummy Family Office" })).closest("tr")!;
    expect(within(row).getByText("CCL-000001")).toBeInTheDocument();
    expect(within(row).getByText("RIA · Non-Individual")).toBeInTheDocument();
    expect(within(row).getByText("PMS · NRI")).toBeInTheDocument();
    expect(within(row).getByText("Outer PMS")).toBeInTheDocument();
    expect(within(row).getByText("Asha Analyst")).toBeInTheDocument();
    expect(screen.getByText("Showing 1–1 of 1 client")).toBeInTheDocument();
    expect(within(row).getByText("No data")).toBeInTheDocument();
  });

  it("hides New client from a Viewer", async () => {
    signedInAs("viewer");
    renderWithClient(<ClientsPage />);
    await screen.findByText("Dummy Family Office");
    expect(screen.queryByRole("button", { name: "New client" })).not.toBeInTheDocument();
  });

  it("searches by name or Client ID", async () => {
    signedInAs("viewer");
    renderWithClient(<ClientsPage />);
    await screen.findByText("Dummy Family Office");
    fireEvent.change(screen.getByRole("searchbox", { name: "Search clients" }), {
      target: { value: "CCL-0001" },
    });
    await waitFor(() =>
      expect(server.calls.some((c) => c.method === "GET" && c.path === "/clients")).toBe(true),
    );
  });

  it("starts with the words typed in the top bar's search", async () => {
    signedInAs("viewer");
    nav.query = "q=Dummy";
    renderWithClient(<ClientsPage />);
    expect(screen.getByRole("searchbox", { name: "Search clients" })).toHaveValue("Dummy");
  });

  it("shows an empty state", async () => {
    signedInAs("analyst");
    server.on("GET /clients", [200, { ...ok([]), meta: { page: 1, pageSize: 25, total: 0 } }]);
    renderWithClient(<ClientsPage />);
    expect(await screen.findByText("No clients yet - create one to get started.")).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: "Search clients" })).toBeDisabled();
  });

  it("asks for a business line and its category before creating", async () => {
    signedInAs("analyst");
    renderWithClient(<ClientsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New client" }));
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "Dummy Trust" } });
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(await screen.findByText("Choose at least one business line.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("checkbox", { name: "PMS" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(await screen.findByText("Choose the PMS category.")).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("creates a client and opens its page", async () => {
    signedInAs("analyst");
    server.on("POST /clients", [201, ok({ ...client, id: "new1" }, "Client CCL-000001 created.")]);
    renderWithClient(<ClientsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New client" }));
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "Dummy Trust" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Outer PMS" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/clients/new1"));
    const body = server.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
    expect(body).toMatchObject({
      name: "Dummy Trust",
      clientType: "family",
      status: "prospect",
      businessLines: [{ businessLine: "outer_pms", category: null }],
    });
    expect(body).not.toHaveProperty("clientCode");
  });

  it("shows the API's message when the Client ID is taken", async () => {
    signedInAs("analyst");
    server.on("POST /clients", [409, fail("Client ID CCL-000001 is already in use.", "DUPLICATE")]);
    renderWithClient(<ClientsPage />);
    fireEvent.click(await screen.findByRole("button", { name: "New client" }));
    fireEvent.change(await screen.findByLabelText("Client name"), { target: { value: "Dummy Trust" } });
    fireEvent.change(screen.getByLabelText("Client ID (optional)"), { target: { value: "ccl-000001" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Outer PMS" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(await screen.findByText("Client ID CCL-000001 is already in use.")).toBeInTheDocument();
    const body = server.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
    expect(body.clientCode).toBe("CCL-000001");
  });
});

describe("toCreateBody", () => {
  it("sends categories only for lines that have them and leaves blanks out", () => {
    const body = toCreateBody({
      clientCode: "",
      name: "Dummy",
      clientType: "individual",
      status: "active",
      relationshipManagerId: "none",
      riskProfile: "none",
      onboardingDate: "",
      notes: "  ",
      lines: {
        ria: { selected: true, category: "individual" },
        pms: { selected: false, category: "nri" },
        outer_pms: { selected: true, category: "" },
      },
    });
    expect(body).toEqual({
      name: "Dummy",
      clientType: "individual",
      status: "active",
      relationshipManagerId: null,
      riskProfile: null,
      onboardingDate: null,
      notes: null,
      businessLines: [
        { businessLine: "ria", category: "individual" },
        { businessLine: "outer_pms", category: null },
      ],
    });
  });
});

describe("todayInIndia", () => {
  it("uses the date in India, not UTC", () => {
    // 20:00 UTC on 31 March is already 1 April in India.
    expect(todayInIndia(new Date("2026-03-31T20:00:00Z"))).toBe("2026-04-01");
  });
});

describe("Client overview", () => {
  const renderPage = (id: string) => renderWithClient(<ClientOverview id={id} />);

  it("shows the client's details and business lines", async () => {
    signedInAs("viewer");
    server.on("GET /clients/c1", [200, ok(client)]);
    server.on("GET /clients/c1/holders", [200, ok([])]);
    server.on("GET /clients/c1/accounts", [200, ok([])]);
    renderPage("c1");
    expect(await screen.findByRole("heading", { name: "Dummy Family Office" })).toBeInTheDocument();
    expect(screen.getByText("CCL-000001")).toBeInTheDocument();
    expect(screen.getByText("PMS · NRI")).toBeInTheDocument();
    expect(screen.getByText("Balanced")).toBeInTheDocument();
    expect(screen.getByText("01-Apr-2026")).toBeInTheDocument();
    expect(await screen.findByText(/^No holders yet\./)).toBeInTheDocument();
  });

  it("says when the client is not found", async () => {
    signedInAs("viewer");
    server.on("GET /clients/gone", [404, fail("Client not found.")]);
    renderPage("gone");
    expect(await screen.findByText("Client not found")).toBeInTheDocument();
  });
});
