import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const toasts = vi.hoisted(() => ({ success: vi.fn(), warning: vi.fn(), info: vi.fn(), error: vi.fn() }));
vi.mock("sonner", () => ({ toast: toasts }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  usePathname: () => "/products",
}));

import { InvestmentsSection } from "@/components/investments/InvestmentsSection";
import { ProductOverview } from "@/components/products/ProductOverview";
import { ProductsList } from "@/components/products/ProductsList";
import { formatAmount, formatPct } from "@/lib/products";
import { useAuthStore } from "@/stores/authStore";
import { fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const product = {
  id: "p1",
  name: "Test Value Fund",
  businessLine: "pms",
  productType: "pms",
  manager: "Test Manager",
  mandate: null,
  currency: "INR",
  inceptionDate: "2020-01-01",
  status: "active",
  accountCount: 2,
  investmentCount: 3,
  dataVersion: 0,
  createdAt: "2026-12-01T06:00:00Z",
  updatedAt: null,
};
const fee = {
  id: "f1",
  scope: "product_default",
  scopeId: "p1",
  feeParty: "product_manager",
  operationFeePct: null,
  managementFeePct: "2.0000",
  performanceFeePct: "20.0000",
  hurdlePct: "10.0000",
  highWaterMark: true,
  catchUp: false,
  crystallisation: "annual",
  effectiveFrom: "2025-04-01",
  effectiveTo: null,
  isCurrent: true,
  approved: true,
  notes: null,
  createdAt: "2026-12-01T06:00:00Z",
};
const investment = {
  id: "i1",
  accountId: "a1",
  accountCode: "TEST-PMS",
  clientId: "c1",
  productId: "p1",
  productName: "Test Value Fund",
  startDate: "2025-04-01",
  endDate: null,
  committedAmount: "1000000.0000",
  subscribedAmount: null,
  currency: "INR",
  status: "active",
  dataVersion: 0,
  createdAt: "2026-12-01T06:00:00Z",
  updatedAt: null,
};

const PERMS: Record<string, string[]> = {
  viewer: ["view_client_data"],
  analyst: ["view_client_data", "create_client", "edit_in_portal"],
  admin: ["view_client_data", "create_client", "edit_in_portal", "manage_users"],
};
function signedInAs(role: "viewer" | "analyst" | "admin") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: false,
    sessionId: "s1", permissions: PERMS[role],
  });
}

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  server.on("GET /products", [200, ok([product])]);
  server.on("GET /products/p1", [200, ok(product)]);
  server.on("GET /products/p1/fee-schedules", [200, ok([fee])]);
  server.on("GET /accounts/a1/investments", [200, ok([investment])]);
  server.on("GET /accounts/a1/fee-schedules", [200, ok([{ ...fee, scope: "client_investment", scopeId: "i1" }])]);
});
afterEach(() => {
  server.restore();
  Object.values(toasts).forEach((fn) => fn.mockReset());
});

describe("formats", () => {
  it("trims percentages and groups amounts the Indian way", () => {
    expect(formatPct("2.0000")).toBe("2%");
    expect(formatPct("1.5000")).toBe("1.5%");
    expect(formatPct(null)).toBe("—");
    expect(formatAmount("1000000.0000")).toBe("10,00,000");
    expect(formatAmount(null)).toBe("—");
  });
});

describe("Products list", () => {
  it("lists products with their use, and only an Admin may add", async () => {
    signedInAs("analyst");
    renderWithClient(<ProductsList />);
    const row = (await screen.findByRole("link", { name: "Test Value Fund" })).closest("tr")!;
    expect(row.querySelector("a")).toHaveAttribute("href", "/products/p1");
    expect(within(row).getAllByText("PMS")).toHaveLength(2); // business line and type
    expect(screen.queryByRole("button", { name: "Add product" })).not.toBeInTheDocument();
  });

  it("lets an Admin add a product", async () => {
    signedInAs("admin");
    server.on("POST /products", [201, ok(product, "Product Test Value Fund added.")]);
    renderWithClient(<ProductsList />);
    fireEvent.click(await screen.findByRole("button", { name: "Add product" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Product name"), { target: { value: "Test Value Fund" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add product" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    expect(server.calls.find((c) => c.method === "POST")!.body).toMatchObject({
      name: "Test Value Fund", businessLine: "pms", productType: "pms", currency: "INR", manager: null,
    });
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Product Test Value Fund added."));
  });
});

describe("Product page", () => {
  it("shows the details and the default fee terms", async () => {
    signedInAs("viewer");
    renderWithClient(<ProductOverview productId="p1" />);
    expect(await screen.findByRole("heading", { name: "Test Value Fund" })).toBeInTheDocument();
    expect(await screen.findByText("20%")).toBeInTheDocument();
    expect(screen.getByText("High-water mark, Annual")).toBeInTheDocument();
    expect(screen.getByText("Current")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New terms" })).not.toBeInTheDocument();
  });

  it("lets an Admin add new fee terms", async () => {
    signedInAs("admin");
    server.on("POST /products/p1/fee-schedules", [201, ok(fee, "Fee terms added.")]);
    renderWithClient(<ProductOverview productId="p1" />);
    fireEvent.click(await screen.findByRole("button", { name: "New terms" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Save terms" }));
    expect(await within(dialog).findByText("Enter at least one fee percentage.")).toBeInTheDocument();
    fireEvent.change(within(dialog).getByLabelText("Management fee % (optional)"), { target: { value: "1.5" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save terms" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    expect(server.calls.find((c) => c.method === "POST")!.body).toMatchObject({
      feeParty: "product_manager", managementFeePct: "1.5", operationFeePct: null, highWaterMark: false,
    });
    await waitFor(() => expect(toasts.success).toHaveBeenCalledWith("Fee terms added."));
  });

  it("says when the product is not found", async () => {
    signedInAs("viewer");
    server.on("GET /products/p9", [404, { isSuccess: false, message: "Product not found.", data: null, errors: [] }]);
    renderWithClient(<ProductOverview productId="p9" />);
    expect(await screen.findByText("Product not found")).toBeInTheDocument();
  });
});

describe("Investments on the account page", () => {
  it("lists investments and their fee terms; a Viewer cannot add", async () => {
    signedInAs("viewer");
    renderWithClient(<InvestmentsSection accountId="a1" />);
    const row = (await screen.findByRole("link", { name: "Test Value Fund" })).closest("tr")!;
    expect(within(row).getByText("10,00,000")).toBeInTheDocument();
    expect(await screen.findByText("Test Value Fund (01-Apr-2025)")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add investment" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New terms" })).not.toBeInTheDocument();
  });

  it("lets an Analyst add fee terms for an investment", async () => {
    signedInAs("analyst");
    server.on("POST /accounts/a1/fee-schedules", [201, ok(fee, "Fee terms added.")]);
    renderWithClient(<InvestmentsSection accountId="a1" />);
    const open = await screen.findByRole("button", { name: "New terms" });
    await waitFor(() => expect(open).toBeEnabled()); // there is an investment to put terms on
    fireEvent.click(open);
    const dialog = await screen.findByRole("dialog");
    fireEvent.change(within(dialog).getByLabelText("Management fee % (optional)"), { target: { value: "1" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Save terms" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    expect(server.calls.find((c) => c.method === "POST")!.body).toMatchObject({
      investmentId: "i1", managementFeePct: "1", feeParty: "product_manager",
    });
  });

  it("lets an Analyst add an investment", async () => {
    signedInAs("analyst");
    server.on("POST /accounts/a1/investments", [201, ok(investment, "Investment in Test Value Fund added.")]);
    renderWithClient(<InvestmentsSection accountId="a1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Add investment" }));
    const dialog = await screen.findByRole("dialog");
    fireEvent.click(within(dialog).getByRole("button", { name: "Add investment" }));
    expect(await within(dialog).findByText("Choose the product.")).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "POST")).toBe(false);
    fireEvent.click(within(dialog).getByLabelText("Product"));
    fireEvent.click(await screen.findByRole("option", { name: "Test Value Fund" }));
    fireEvent.change(within(dialog).getByLabelText("Start date"), { target: { value: "2025-04-01" } });
    fireEvent.change(within(dialog).getByLabelText("Committed amount (optional)"), { target: { value: "500000" } });
    fireEvent.click(within(dialog).getByRole("button", { name: "Add investment" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "POST")).toBe(true));
    expect(server.calls.find((c) => c.method === "POST")!.body).toMatchObject({
      productId: "p1", startDate: "2025-04-01", committedAmount: "500000", subscribedAmount: null, status: "active",
    });
  });
});
