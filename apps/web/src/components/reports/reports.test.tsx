import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ query: "", replace: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: nav.replace, push: vi.fn() }),
  useSearchParams: () => new URLSearchParams(nav.query),
  usePathname: () => "/reports",
}));

import ReportsPage from "@/app/(intelbook)/reports/page";
import { ClientReports } from "@/components/reports/ClientReports";
import { REPORT_GIVE_UP_MS, REPORT_POLL_MS, ReportDialog } from "@/components/reports/ReportDialog";
import { listPoll } from "@/lib/reports";
import { useAuthStore } from "@/stores/authStore";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";

const CLIENT = "11111111-1111-4111-8111-111111111111";
const client = { id: CLIENT, name: "Dummy Family", clientCode: "CCL-000001" };
const base = {
  id: "r1", clientId: CLIENT, clientName: "Dummy Family", clientCode: "CCL-000001", format: "pdf" as const,
  reportDate: "2026-11-30", sections: ["cover"], status: "ready" as const, isDraft: true, fileSize: 1000,
  failureDetail: null as string | null, generatedBy: "Test Viewer", generatedAt: "2026-12-01T05:00:00Z",
  requestedAt: "2026-12-01T05:00:00Z",
};
const list = (rows: unknown[], total = rows.length) => ({ ...ok(rows), meta: { page: 1, pageSize: 50, total } });

let server: FakeApi;
let asked: Record<string, unknown>[];
let opened: { href: string; name: string }[];
beforeEach(() => {
  nav.query = "";
  nav.replace.mockClear();
  asked = [];
  opened = [];
  server = fakeApi();
  useAuthStore.getState().setMe({
    id: "me", email: "v@crest.test", fullName: "Test Viewer", role: "viewer", mfaEnabled: true, sessionId: "s1",
    permissions: ["view_client_data", "generate_reports"],
  });
  server.on("GET /reports", (config) => {
    asked.push(Object.fromEntries(Object.entries(config.params ?? {}).filter(([, v]) => v !== undefined)));
    return [200, list([base], 120)];
  });
  server.on("GET /reports/r1/download", [
    200, ok({ url: "/api/v1/intelbook/files/x.pdf?sig=1", filename: "CCL-000001.pdf", expiresAt: "2026-12-01T06:00:00Z" }),
  ]);
  vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
    opened.push({ href: this.getAttribute("href") ?? "", name: this.download });
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  server.restore();
});

const posts = () => server.calls.filter((c) => c.method === "POST");

describe("Generate report", () => {
  it("asks for the usual report, with the cover and disclaimer fixed", async () => {
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([base])]);
    server.on("GET /reports/r1", [200, ok(base)]);
    renderWithClient(<ReportDialog client={client} onClose={() => {}} />);
    for (const name of ["Cover (always included)", "Disclaimer (always included)"]) {
      expect(screen.getByRole("checkbox", { name })).toBeChecked();
      expect(screen.getByRole("checkbox", { name })).toBeDisabled();
    }
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(await screen.findByText("Ready. Marked as a draft: the disclaimer is not approved yet.")).toBeInTheDocument();
    expect(posts()).toEqual([expect.objectContaining({
      body: { formats: ["pdf"], sections: ["cover", "summary", "allocation", "holdings", "disclaimer"] },
    })]);
  });

  it("sends the date, both formats and the chosen sections, and says which show today", async () => {
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([base, { ...base, id: "r2", format: "xlsx" }])]);
    server.on("GET /reports/r1", [200, ok(base)]);
    server.on("GET /reports/r2", [200, ok({ ...base, id: "r2", format: "xlsx" })]);
    renderWithClient(<ReportDialog client={client} asOf="2026-01-31" onClose={() => {}} />);
    expect(screen.getByLabelText("Report date")).toHaveValue("2026-01-31");
    expect(screen.queryByText(/whatever the report date/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByLabelText("Excel"));
    fireEvent.click(screen.getByLabelText("Allocation"));
    fireEvent.click(screen.getByLabelText("Action plan"));
    expect(screen.getByText(/whatever the report date/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(await screen.findAllByRole("button", { name: /^Download/ })).toHaveLength(2);
    expect(posts()[0].body).toEqual({
      reportDate: "2026-01-31", formats: ["pdf", "xlsx"],
      sections: ["cover", "summary", "holdings", "actions", "disclaimer"],
    });
  });

  it("does not send what cannot work, and shows why the server refused", async () => {
    server.on(`POST /clients/${CLIENT}/reports`, [409, fail("This client has no holdings.", "NO_HOLDINGS")]);
    renderWithClient(<ReportDialog client={client} asOf="2999-01-01" onClose={() => {}} />);
    expect(screen.getByLabelText("Report date")).toHaveValue(""); // not a future date from the page
    const go = () => fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    fireEvent.click(screen.getByLabelText("PDF"));
    go();
    expect(screen.getByRole("alert")).toHaveTextContent("Choose PDF, Excel or both.");
    fireEvent.click(screen.getByLabelText("PDF"));
    fireEvent.change(screen.getByLabelText("Report date"), { target: { value: "2999-01-01" } });
    go();
    expect(screen.getByRole("alert")).toHaveTextContent("The report date cannot be in the future.");
    expect(posts()).toHaveLength(0);
    fireEvent.change(screen.getByLabelText("Report date"), { target: { value: "" } });
    go();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("This client has no holdings."));
  });

  it("refuses a date that is only partly typed, and takes it once cleared", async () => {
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([base])]);
    server.on("GET /reports/r1", [200, ok(base)]);
    renderWithClient(<ReportDialog client={client} onClose={() => {}} />);
    // What Chromium does: an empty value, badInput, and no event.
    const validity = { badInput: true };
    Object.defineProperty(screen.getByLabelText("Report date"), "validity", { get: () => validity });
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a full date");
    expect(posts()).toHaveLength(0);
    validity.badInput = false;
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
  });

  it("follows a file until it is ready, and shows why one failed", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let status = "queued";
    const waiting = { ...base, status: "queued", isDraft: false };
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([waiting, { ...waiting, id: "r2", format: "xlsx" }])]);
    server.on("GET /reports/r1", () => [200, ok({ ...base, status })]);
    server.on("GET /reports/r2", () => [
      200, ok({ ...waiting, id: "r2", format: "xlsx", status: "failed", failureDetail: "Too many rows." }),
    ]);
    renderWithClient(<ReportDialog client={client} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    expect(await screen.findByText("Too many rows.")).toBeInTheDocument();
    expect(screen.getByText("Waiting…")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Download/ })).not.toBeInTheDocument();
    status = "ready";
    await act(() => vi.advanceTimersByTimeAsync(REPORT_POLL_MS + 100));
    fireEvent.click(await screen.findByRole("button", { name: "Download PDF, CCL-000001, 30-Nov-2026" }));
    await waitFor(() =>
      expect(opened).toEqual([{ href: "/api/v1/intelbook/files/x.pdf?sig=1", name: "CCL-000001.pdf" }]));
    // Finished: nothing is asked again.
    const before = server.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(REPORT_POLL_MS * 3));
    expect(server.calls.filter((c) => c.path.startsWith("/reports/r")).length)
      .toBe(server.calls.slice(0, before).filter((c) => c.path.startsWith("/reports/r")).length);
  });

  it("stops asking after five minutes and says where the report will be", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([{ ...base, status: "queued" }])]);
    server.on("GET /reports/r1", [200, ok({ ...base, status: "queued" })]);
    renderWithClient(<ReportDialog client={client} onClose={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Generate" }));
    await screen.findByText("Waiting…");
    await act(() => vi.advanceTimersByTimeAsync(REPORT_GIVE_UP_MS));
    expect(screen.getByText(/longer than usual/)).toBeInTheDocument();
    const before = server.calls.length;
    await act(() => vi.advanceTimersByTimeAsync(REPORT_POLL_MS * 5));
    expect(server.calls).toHaveLength(before);
  });
});

describe("Reports page", () => {
  it("is not shown without the permission", () => {
    useAuthStore.getState().setMe({
      id: "me", email: "v@crest.test", fullName: "V", role: "viewer", mfaEnabled: true, sessionId: "s1", permissions: [],
    });
    renderWithClient(<ReportsPage />);
    expect(screen.getByText("You do not have access to this page.")).toBeInTheDocument();
    expect(server.calls).toHaveLength(0);
  });

  it("lists the archive with drafts and failures, and a Viewer can download", async () => {
    server.on("GET /reports", [200, list([
      base,
      { ...base, id: "r2", isDraft: false, format: "xlsx" },
      { ...base, id: "r3", status: "failed", isDraft: false, failureDetail: "Letters the PDF cannot show." },
    ])]);
    renderWithClient(<ReportsPage />);
    const rows = (await screen.findAllByRole("row")).slice(1);
    expect(rows).toHaveLength(3);
    expect(within(rows[0]).getByText("Draft")).toBeInTheDocument();
    expect(within(rows[0]).getByText("30-Nov-2026")).toBeInTheDocument();
    expect(within(rows[0]).getByRole("link", { name: "Dummy Family" })).toHaveAttribute("href", `/clients/${CLIENT}`);
    expect(within(rows[1]).queryByText("Draft")).not.toBeInTheDocument();
    expect(within(rows[2]).getByText("Letters the PDF cannot show.")).toBeInTheDocument();
    expect(within(rows[2]).queryByRole("button")).not.toBeInTheDocument();
    fireEvent.click(within(rows[0]).getByRole("button", { name: /^Download/ }));
    await waitFor(() => expect(opened).toHaveLength(1));
  });

  it("filters by the client in the address and by date, going back to page 1", async () => {
    nav.query = `client=${CLIENT}`;
    server.on(`GET /clients/${CLIENT}`, [200, ok(client)]);
    renderWithClient(<ReportsPage />);
    expect(await screen.findByText("120 reports · Page 1 of 3")).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByText("Dummy Family").length).toBeGreaterThan(1));
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(asked.at(-1)).toEqual({ client_id: CLIENT, page: 2, page_size: 50 }));
    fireEvent.change(screen.getByLabelText("Report date from"), { target: { value: "2026-11-01" } });
    await waitFor(() =>
      expect(asked.at(-1)).toEqual({ client_id: CLIENT, date_from: "2026-11-01", page: 1, page_size: 50 }));
    const before = asked.length;
    fireEvent.change(screen.getByLabelText("Report date to"), { target: { value: "2026-10-01" } });
    expect(screen.getByRole("alert")).toHaveTextContent("The start date is after the end date.");
    expect(asked).toHaveLength(before);
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(nav.replace).toHaveBeenCalledWith("/reports");
  });

  it("finds a client to filter by, and one to report on", async () => {
    server.on("GET /clients", [200, list([client])]);
    server.on(`POST /clients/${CLIENT}/reports`, [202, ok([base])]);
    server.on("GET /reports/r1", [200, ok(base)]);
    renderWithClient(<ReportsPage />);
    fireEvent.change(await screen.findByLabelText("Client"), { target: { value: "dummy" } });
    fireEvent.click(await screen.findByRole("button", { name: /Dummy Family/ }));
    expect(nav.replace).toHaveBeenCalledWith(`/reports?client=${CLIENT}`);

    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
    const dialog = within(await screen.findByRole("dialog"));
    fireEvent.click(dialog.getByRole("button", { name: "Generate" }));
    expect(dialog.getByRole("alert")).toHaveTextContent("Choose the client.");
    fireEvent.change(dialog.getByLabelText("Client"), { target: { value: "dummy" } });
    await dialog.findByRole("button", { name: /Dummy Family/ });
    fireEvent.keyDown(dialog.getByLabelText("Client"), { key: "Enter" }); // the only match
    fireEvent.click(dialog.getByRole("button", { name: "Generate" }));
    await waitFor(() => expect(posts()).toHaveLength(1));
  });
});

describe("Reports page, over time", () => {
  it("goes back to page 1 when the client in the address changes", async () => {
    renderWithClient(<ReportsPage />);
    await screen.findByText("120 reports · Page 1 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await screen.findByText("120 reports · Page 2 of 3");
    nav.query = `client=${CLIENT}`;
    fireEvent.click(screen.getByRole("button", { name: "Generate report" })); // draws the page again
    await waitFor(() => expect(asked.at(-1)).toEqual({ client_id: CLIENT, page: 1, page_size: 50 }));
  });

  it("keeps the rows while a page loads, but not when a filter changes", async () => {
    renderWithClient(<ReportsPage />);
    await screen.findByText("120 reports · Page 1 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("table")).toBeInTheDocument();
    await waitFor(() => expect(asked).toHaveLength(2));
    fireEvent.change(screen.getByLabelText("Report date from"), { target: { value: "2026-11-01" } });
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.getByText("Loading reports…")).toBeInTheDocument();
    expect(await screen.findByRole("table")).toBeInTheDocument();
  });

  it("shows a report as ready without a reload", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let status = "generating";
    const row = { ...base, requestedAt: new Date().toISOString() };
    server.on("GET /reports", () => [200, list([{ ...row, status }])]);
    server.on(`GET /clients/${CLIENT}/reports`, () => [200, list([{ ...row, status }])]);
    renderWithClient(<><ReportsPage /><ClientReports clientId={CLIENT} /></>);
    await waitFor(() => expect(screen.getAllByText("Being made")).toHaveLength(2));
    status = "ready";
    await act(() => vi.advanceTimersByTimeAsync(3100));
    await waitFor(() => expect(screen.getAllByRole("button", { name: /^Download/ })).toHaveLength(2));
  });

  it("keeps asking for a minute after the dialog closes, for a report a filter still hides", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderWithClient(<ReportsPage />);
    await screen.findByText("120 reports · Page 1 of 3");
    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
    fireEvent.click(await screen.findByRole("button", { name: "Cancel" }));
    const before = asked.length;
    await act(() => vi.advanceTimersByTimeAsync(3100));
    expect(asked.length).toBeGreaterThan(before);
    await act(() => vi.advanceTimersByTimeAsync(63_000));
    const after = asked.length;
    await act(() => vi.advanceTimersByTimeAsync(30_000));
    expect(asked).toHaveLength(after);
  });
});

describe("Reports on the client page", () => {
  it("shows the newest and links to the rest", async () => {
    server.on(`GET /clients/${CLIENT}/reports`, [200, list([base], 9)]);
    renderWithClient(<ClientReports clientId={CLIENT} />);
    expect(await screen.findByRole("link", { name: "All 9 reports" })).toHaveAttribute("href", `/reports?client=${CLIENT}`);
    expect(screen.queryByText("Dummy Family")).not.toBeInTheDocument();
  });
});

describe("listPoll", () => {
  it("asks again only while a recent report is being made", () => {
    const now = new Date("2026-12-01T05:05:00Z").getTime();
    const row = { ...base, status: "generating" as const };
    expect(listPoll([base], now)).toBe(false);
    expect(listPoll([base, row], now)).toBe(3000);
    expect(listPoll([row], now + 10 * 60_000)).toBe(false);
    expect(listPoll(undefined, now)).toBe(false);
  });
});
