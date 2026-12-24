import { act, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ push: vi.fn() }));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: nav.push, replace: vi.fn() }),
  usePathname: () => "/uploads",
}));

import { TemplateMenu } from "@/components/uploads/TemplateMenu";
import { UploadProgress } from "@/components/uploads/UploadProgress";
import { UploadWizard } from "@/components/uploads/UploadWizard";
import { fileNameFrom, fileProblem } from "@/lib/uploads";
import { fail, fakeApi, ok, type FakeApi } from "@/test/fakeApi";
import { renderWithClient } from "@/test/render";
import { useAuthStore } from "@/stores/authStore";

const upload = {
  id: "u1",
  clientId: "c1",
  clientCode: "CCL-000001",
  clientName: "Dummy Family",
  originalFilename: "dummy.xlsx",
  fileSize: 2048,
  status: "review_required",
  templateVersion: "IB-T1.0",
  rowCount: 12,
  errorCount: 1,
  warningCount: 1,
  addedCount: 1,
  updatedCount: 2,
  removedCount: 0,
  missingCount: 0,
  uploadedBy: "Dummy Analyst",
  uploadedAt: "2026-12-17T06:00:00Z",
  processedAt: "2026-12-17T06:00:05Z",
  failureDetail: null,
  expired: false,
  dataVersion: 1,
  run: 1,
  staleOverridden: false,
};
const issues = [
  { id: "i1", code: "E-102", level: "error", sheetName: "Accounts", rowNumber: null, columnName: null, message: "Sheet 'Accounts' is missing.", acknowledged: false },
  { id: "i2", code: "W-001", level: "warning", sheetName: null, rowNumber: null, columnName: null, message: "This exact file was uploaded on 01-Dec-2026 06:00 UTC by Dummy Analyst.", acknowledged: false, changeId: null },
  { id: "i3", code: "D-322", level: "decision", sheetName: "Equity", rowNumber: 3, columnName: "Instrument Name", message: "Equity row 3: no instrument found for 'Mystery Co'. Pick an existing one or create a new one.", acknowledged: false, changeId: "c3" },
  { id: "i4", code: "I-401", level: "info", sheetName: "Equity", rowNumber: null, columnName: null, message: "Equity: Invested was worked out as Qty × Avg Cost on 2 rows.", acknowledged: false, changeId: null },
];
const review = {
  batches: [
    { id: "b1", accountCode: "ACC-1", accountLabel: "Main demat", asOfDate: "2026-12-01", rowsParsed: 3, rowsMatched: 2, rowsFailed: 0, investedBefore: "2000.0000", investedAfter: "1100.0000", valueBefore: "2400.0000", valueAfter: "1620.0000" },
    { id: "b2", accountCode: "ACC-2", accountLabel: null, asOfDate: "2026-12-01", rowsParsed: 1, rowsMatched: 1, rowsFailed: 0, investedBefore: null, investedAfter: "500.0000", valueBefore: null, valueAfter: "700.0000" },
  ],
  sheets: [
    { sheetName: "Equity", added: 1, updated: 1, unchanged: 0, removed: 1, missing: 0 },
    { sheetName: "Mutual Funds", added: 0, updated: 0, unchanged: 2, removed: 0, missing: 0 },
  ],
  issueCounts: { error: 1, decision: 1, warning: 1, info: 1 },
  blockers: [{ code: "errors", message: "1 error(s) must be fixed in the file.", count: 1 }],
};
const change = (over: Record<string, unknown>) => ({
  id: "c1", sheetName: "Equity", rowNumber: 2, accountCode: "ACC-1", asOfDate: "2026-12-01", changeType: "updated",
  instrumentName: "Alpha Ltd", oldValues: { quantity: "10", market_value: "1200" }, newValues: { quantity: "12", market_value: "1500" },
  changedFields: ["quantity", "market_value"], matchedInstrumentId: "i-1", matchMethod: "isin", matchScore: "100", candidates: null, decision: null, entityType: "holding_line", naturalKey: null, applyMissing: false, ...over,
});

let server: FakeApi;
beforeEach(() => {
  server = fakeApi();
  URL.createObjectURL = vi.fn(() => "blob:x");
  URL.revokeObjectURL = vi.fn();
});
afterEach(() => {
  server.restore();
  nav.push.mockReset();
  vi.useRealTimers();
});

const file = (name: string, size = 100) => new File([new Uint8Array(size)], name);

describe("file checks", () => {
  it("refuses what the server would refuse", () => {
    expect(fileProblem(file("a.xlsx"))).toBeNull();
    expect(fileProblem(file("A.XLSX"))).toBeNull();
    expect(fileProblem(file("a.xls"))).toMatch(/Only .xlsx files/);
    expect(fileProblem(file("a.xlsm"))).toMatch(/Only .xlsx files/);
    expect(fileProblem(file("a.xlsx", 0))).toMatch(/empty/);
    expect(fileProblem({ name: "a.xlsx", size: 26 * 1024 * 1024 } as File)).toMatch(/too large/);
  });
  it("takes the file name from the download header", () => {
    expect(fileNameFrom('attachment; filename="IntelBook_CCL-000001_2026-12-17_current.xlsx"', "x")).toBe(
      "IntelBook_CCL-000001_2026-12-17_current.xlsx",
    );
    expect(fileNameFrom(undefined, "fallback.xlsx")).toBe("fallback.xlsx");
  });
});

describe("Download template", () => {
  it("offers the three modes for a client and asks for the one chosen", async () => {
    server.on("GET /clients/c1/template", [200, new Blob(["x"])]);
    renderWithClient(<TemplateMenu clientId="c1" />);
    fireEvent.pointerDown(screen.getByRole("button", { name: /Download template/ }), { button: 0 });
    expect(await screen.findByRole("menuitem", { name: "Blank template" })).toBeInTheDocument();
    expect(screen.getByRole("menuitem", { name: "Pre-filled: next update" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("menuitem", { name: "Pre-filled: current data" }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/clients/c1/template")).toBe(true));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
  });

  it("without a client it is one button for the blank template", async () => {
    server.on("GET /template", [200, new Blob(["x"])]);
    renderWithClient(<TemplateMenu />);
    fireEvent.click(screen.getByRole("button", { name: "Download blank template" }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/template")).toBe(true));
  });

  it("says when the download fails", async () => {
    server.on("GET /template", [503, fail("The template is not available. Try again shortly.")]);
    renderWithClient(<TemplateMenu />);
    fireEvent.click(screen.getByRole("button", { name: "Download blank template" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The template is not available");
  });
});

describe("Upload wizard", () => {
  beforeEach(() => {
    server.on("GET /uploads", [200, { ...ok([upload]), meta: { page: 1, pageSize: 10, total: 1 } }]);
  });

  it("lists recent uploads and blocks a file that is not .xlsx", async () => {
    renderWithClient(<UploadWizard />);
    expect(await screen.findByRole("link", { name: "dummy.xlsx" })).toHaveAttribute("href", "/uploads/u1");
    const input = screen.getByLabelText("Choose the .xlsx file");
    fireEvent.change(input, { target: { files: [file("notes.xls")] } });
    expect(await screen.findByRole("alert")).toHaveTextContent("Only .xlsx files");
    expect(screen.getByRole("button", { name: "Upload file" })).toBeDisabled();
  });

  it("sends the file and goes to the processing page", async () => {
    server.on("POST /uploads", [201, ok({ ...upload, status: "uploaded" })]);
    renderWithClient(<UploadWizard />);
    fireEvent.change(screen.getByLabelText("Choose the .xlsx file"), { target: { files: [file("dummy.xlsx")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload file" }));
    await waitFor(() => expect(nav.push).toHaveBeenCalledWith("/uploads/u1"));
    expect(server.calls.some((c) => c.method === "POST" && c.path === "/uploads")).toBe(true);
  });

  it("shows the server's reason when the upload is refused", async () => {
    server.on("POST /uploads", [400, fail("Macro-enabled files are not accepted.", "E-003")]);
    renderWithClient(<UploadWizard />);
    fireEvent.change(screen.getByLabelText("Choose the .xlsx file"), { target: { files: [file("dummy.xlsx")] } });
    fireEvent.click(screen.getByRole("button", { name: "Upload file" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Macro-enabled files are not accepted.");
    expect(nav.push).not.toHaveBeenCalled();
  });
});

describe("Upload progress", () => {
  it("shows the client large, the counts and the problems once read", async () => {
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok(issues)]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText("Dummy Family")).toBeInTheDocument();
    expect(screen.getByText("CCL-000001")).toBeInTheDocument();
    expect(screen.getByText(/12 rows read · 1 added · 2 updated · 0 removed · 1 warnings · 1 errors/)).toBeInTheDocument();
    expect(await screen.findByText("Sheet 'Accounts' is missing.")).toBeInTheDocument();
    // Decisions and notes are listed too, not only errors and warnings.
    expect(screen.getByText(/no instrument found for 'Mystery Co'/)).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Decisions needed" })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: "Notes" })).toBeInTheDocument();
    expect(screen.getByText(/This exact file was uploaded/)).toBeInTheDocument();
    expect(screen.getByText(/cannot be committed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to the client" })).toHaveAttribute("href", "/clients/c1");
  });

  it("shows totals per account and the changes of the chosen sheet and kind", async () => {
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok(issues)]);
    server.on("GET /uploads/u1/review", [200, ok(review)]);
    const asked: Record<string, unknown>[] = [];
    server.on("GET /uploads/u1/changes", (config) => {
      asked.push({ ...(config.params as Record<string, unknown>) });
      const p = config.params as Record<string, unknown>;
      if (p.sheet === "Mutual Funds") {
        return [200, { ...ok([change({ id: "c9", sheetName: "Mutual Funds", changeType: "unchanged", instrumentName: "Beta Fund", changedFields: [] })]), meta: { total: 1 } }];
      }
      const all = [
        change({}),
        change({ id: "c3", rowNumber: 3, changeType: "added", instrumentName: "Mystery Co", oldValues: null, newValues: { quantity: "1", market_value: "120" }, changedFields: [], matchedInstrumentId: null, matchMethod: null }),
        change({ id: "c4", rowNumber: null, changeType: "removed", instrumentName: "Gamma Ltd", newValues: null, changedFields: [] }),
      ];
      const rows = p.change_type ? all.filter((c) => c.changeType === p.change_type) : all;
      return [200, { ...ok(rows), meta: { total: rows.length } }];
    });
    renderWithClient(<UploadProgress id="u1" />);

    const totals = await screen.findByRole("region", { name: "Totals per account" });
    expect(totals).toHaveTextContent("ACC-1");
    expect(totals).toHaveTextContent("Main demat");
    expect(totals).toHaveTextContent("2,400 → 1,620");
    expect(totals).toHaveTextContent("-780 (-32.5%)"); // a change in rupees and in percent
    expect(totals).toHaveTextContent("— → 700"); // a new account has no before

    // Updated cells show the old value struck through next to the new one.
    expect(await screen.findAllByTitle("Previous value")).not.toHaveLength(0);
    expect(screen.getAllByTitle("Previous value")[0]).toHaveTextContent("10");
    expect(screen.getAllByTitle("New value")[0]).toHaveTextContent("12");
    expect(screen.getByText("not matched yet")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Added/ }));
    await waitFor(() => expect(asked.some((p) => p.change_type === "added")).toBe(true));
    fireEvent.click(screen.getByRole("tab", { name: /Mutual Funds/ }));
    expect(await screen.findByText("Beta Fund")).toBeInTheDocument();
    expect(asked.some((p) => p.sheet === "Mutual Funds" && !p.change_type)).toBe(true); // filter reset
    expect(screen.getByRole("tab", { name: /Mutual Funds/ })).toHaveAttribute("aria-selected", "true");
  });

  it("says why a row is updated even when the field has no column, and keeps small changes visible", async () => {
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok({ ...review, batches: [{ ...review.batches[0], rowsFailed: 2 }] })]);
    server.on("GET /uploads/u1/changes", [
      200,
      {
        ...ok([
          change({
            oldValues: { quantity: "10.001", market_value: "1200", currency: "INR", fx_rate: "1" },
            newValues: { quantity: "10.004", market_value: "1200", currency: "USD", fx_rate: "84" },
            changedFields: ["quantity", "currency", "fx_rate"],
          }),
        ]),
        meta: { total: 1 },
      },
    ]);
    renderWithClient(<UploadProgress id="u1" />);
    const totals = await screen.findByRole("region", { name: "Totals per account" });
    expect(totals).toHaveTextContent("2 rows could not be read: totals are incomplete");
    expect(totals).not.toHaveTextContent("-32.5%"); // no change is claimed from incomplete totals
    expect(totals).toHaveTextContent("400 → 520"); // P&L: value less invested, before and after
    expect((await screen.findAllByTitle("Previous value"))[0]).toHaveTextContent("10.001");
    expect(screen.getAllByTitle("New value")[0]).toHaveTextContent("10.004");
    expect(screen.getByText(/also changed: Currency INR → USD, FX rate 1 → 84/)).toBeInTheDocument();
  });

  it("says so when the review cannot be loaded or the file has nothing to compare", async () => {
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/review", [500, fail("Something went wrong. Please try again.")]);
    const first = renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/The review could not be loaded/)).toBeInTheDocument();
    first.unmount();
    server.on("GET /uploads/u1/review", [200, ok({ batches: [], sheets: [], issueCounts: { error: 0, decision: 0, warning: 0, info: 0 } })]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/no holdings to compare/)).toBeInTheDocument();
  });

  it("moves between sheet tabs with the arrow keys", async () => {
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok(review)]);
    server.on("GET /uploads/u1/changes", [200, { ...ok([change({})]), meta: { total: 1 } }]);
    renderWithClient(<UploadProgress id="u1" />);
    const first = await screen.findByRole("tab", { name: /Equity/ });
    expect(first).toHaveAttribute("tabindex", "0");
    expect(screen.getByRole("tab", { name: /Mutual Funds/ })).toHaveAttribute("tabindex", "-1");
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: /Mutual Funds/ })).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel")).toHaveAttribute("aria-labelledby", screen.getByRole("tab", { name: /Mutual Funds/ }).id);
  });

  it("says so when no client was found, and when the file could not be read", async () => {
    server.on("GET /uploads/u1", [200, ok({ ...upload, clientId: null, clientName: null, clientCode: null, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    const first = renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/No existing client was found/)).toBeInTheDocument();
    first.unmount();
    server.on("GET /uploads/u1", [200, ok({ ...upload, status: "failed", failureDetail: "FileStoreError" })]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByRole("alert")).toHaveTextContent("The file could not be read (FileStoreError)");
  });

  it("keeps polling while the file is being read, then shows the result", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let status = "processing";
    server.on("GET /uploads/u1", () => [200, ok({ ...upload, status, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/Reading your file/)).toBeInTheDocument();
    status = "review_required";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3100);
    });
    expect(await screen.findByText(/12 rows read/)).toBeInTheDocument();
  });

  it("stops after three failed polls and offers a retry", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server.on("GET /uploads/u1", [500, fail("Something went wrong. Please try again.")]);
    renderWithClient(<UploadProgress id="u1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(await screen.findByText("The upload status could not be loaded")).toBeInTheDocument();
    const polls = server.calls.filter((c) => c.path === "/uploads/u1").length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000);
    });
    expect(server.calls.filter((c) => c.path === "/uploads/u1").length).toBe(polls); // stopped
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText(/12 rows read/)).toBeInTheDocument();
  });
});

function signedInAs(role: "analyst" | "admin") {
  useAuthStore.getState().setMe({
    id: "me", email: "me@crest.test", fullName: "Me", role, mfaEnabled: role === "admin",
    sessionId: "s1", permissions: [],
  });
}
const warn = (over: Record<string, unknown>) => ({
  id: "w1", code: "W-301", level: "warning", sheetName: "Equity", rowNumber: 3, columnName: null,
  message: "Equity row 3: Qty x Price differs from Market Value.", acknowledged: false, changeId: "c3", ...over,
});

describe("Review actions", () => {
  beforeEach(() => {
    server.on("GET /uploads/u1/review", [200, ok(review)]);
  });

  it("acknowledges a warning, and all warnings of one code", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/issues", [200, ok([warn({}), warn({ id: "w2", rowNumber: 4 })])]);
    server.on("POST /uploads/u1/issues/w1/acknowledge", [200, ok({ acknowledged: 1 })]);
    server.on("POST /uploads/u1/issues/acknowledge", [200, ok({ acknowledged: 2 })]);
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Acknowledge W-301, Equity, row 3/ }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/uploads/u1/issues/w1/acknowledge")).toBe(true));
    fireEvent.click(await screen.findByRole("button", { name: "Acknowledge all 2 of W-301" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/issues/acknowledge")?.body).toEqual({ code: "W-301" }),
    );
  });

  it("lets an Admin override a stale file with a reason, and tells an Analyst to ask", async () => {
    const stale = warn({ id: "w9", code: "W-002", sheetName: null, rowNumber: null, message: "This file was downloaded before an update." });
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/issues", [200, ok([stale])]);
    server.on("POST /uploads/u1/stale-override", [200, ok({ ...upload, staleOverridden: true })]);
    signedInAs("analyst");
    const first = renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/ask an Admin to override/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Override/ })).toBeNull();
    first.unmount();

    signedInAs("admin");
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Override…" }));
    const save = screen.getByRole("button", { name: "Override" });
    expect(save).toBeDisabled(); // a reason is needed
    fireEvent.change(screen.getByLabelText("Reason for the override"), { target: { value: "Client confirmed" } });
    fireEvent.click(save);
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/stale-override")?.body).toEqual({ reason: "Client confirmed" }),
    );
  });

  it("decides an instrument from the candidates and offers to re-run the checks", async () => {
    signedInAs("analyst");
    const unmatched = change({
      id: "c3", rowNumber: 3, changeType: "added", instrumentName: "Mystery Co", matchedInstrumentId: null,
      matchMethod: null, oldValues: null, newValues: { quantity: "5" }, changedFields: [],
      candidates: [{ instrumentId: "i-9", name: "Mystery Corp Ltd", isin: "INE000000019", score: "84.0" }],
    });
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([unmatched])]);
    server.on("POST /uploads/u1/matches/c3", [200, ok({ ...unmatched, decision: { action: "pick", instrumentId: "i-9", applied: false } })]);
    server.on("POST /uploads/u1/reprocess", [200, ok({ ...upload, status: "uploaded", run: 2 })]);
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: /Use Mystery Corp Ltd/ }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/matches/c3")?.body).toEqual({
        action: "pick", instrumentId: "i-9",
      }),
    );
    expect(await screen.findByText(/Your decisions are saved/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Re-run checks" })[0]);
    await waitFor(() => expect(server.calls.some((c) => c.path === "/uploads/u1/reprocess")).toBe(true));
    await waitFor(() => expect(screen.queryByText(/Your decisions are saved/)).toBeNull());
  });

  it("asks for the issues again once the checks have run again", async () => {
    signedInAs("analyst");
    const warning = {
      id: "w1", code: "W-301", level: "warning", sheetName: "Equity", rowNumber: 2, columnName: null,
      message: "Quantity × price does not match.", acknowledged: false, changeId: null,
    };
    server.on("GET /uploads/u1", [200, ok({ ...upload, run: 1 })]);
    server.on("GET /uploads/u1/issues", [200, ok([warning])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok(review)]);
    server.on("POST /uploads/u1/reprocess", [200, ok({ ...upload, status: "uploaded", run: 2 })]);
    renderWithClient(<UploadProgress id="u1" />, 30_000); // answers are kept 30 s, as in the app
    expect(await screen.findByText(/Quantity × price/)).toBeInTheDocument();
    // While the new run is being read it has no issues yet.
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1", [200, ok({ ...upload, status: "processing", run: 2 })]);
    fireEvent.click(screen.getByRole("button", { name: "Re-run checks" }));
    await waitFor(() => expect(screen.queryByText(/Quantity × price/)).toBeNull());
    server.on("GET /uploads/u1/issues", [200, ok([warning])]);
    server.on("GET /uploads/u1", [200, ok({ ...upload, run: 2 })]);
    expect(await screen.findByText(/Quantity × price/, undefined, { timeout: 6_000 })).toBeInTheDocument();
  }, 12_000);

  it("asks to create an unknown client, needs the business lines, and sends them", async () => {
    signedInAs("analyst");
    const ask = {
      id: "n1", code: "D-105", level: "decision", sheetName: "Client", rowNumber: null, columnName: null,
      message: "Create new client CCL-000777? No client has this ID yet.", acknowledged: false, changeId: null,
    };
    server.on("GET /uploads/u1", [200, ok({ ...upload, clientId: null, clientCode: null, clientName: null, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([ask])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("POST /uploads/u1/new-client", [200, ok({ ...upload, status: "uploaded" })]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/Create new client CCL-000777\?/)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(await screen.findByText("Choose at least one business line.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("checkbox", { name: "PMS" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    expect(await screen.findByText("Choose the PMS category.")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("PMS category"), { target: { value: "nri" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Outer PMS" }));
    fireEvent.click(screen.getByRole("button", { name: "Create client" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/new-client")?.body).toEqual({
        businessLines: [
          { businessLine: "pms", category: "nri" },
          { businessLine: "outer_pms", category: null },
        ],
      }),
    );
  });

  it("can create a new instrument instead", async () => {
    signedInAs("analyst");
    const unmatched = change({
      id: "c3", rowNumber: 3, changeType: "added", instrumentName: "Mystery Co", matchedInstrumentId: null, matchMethod: null,
    });
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([unmatched])]);
    server.on("POST /uploads/u1/matches/c3", [200, ok(unmatched)]);
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Create a new instrument" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/matches/c3")?.body).toEqual({ action: "create" }),
    );
    expect(await screen.findByText(/A new instrument will be created/)).toBeInTheDocument();
  });

  it("downloads the file with the problems marked, and says when that fails", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok(upload)]);
    server.on("GET /uploads/u1/issues", [200, ok(issues)]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/error-file", [200, new Blob(["x"])]);
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Download file with problems marked" }));
    await waitFor(() => expect(URL.createObjectURL).toHaveBeenCalled());
    server.on("GET /uploads/u1/error-file", [409, fail("This upload is still being read.")]);
    fireEvent.click(screen.getByRole("button", { name: "Download file with problems marked" }));
    expect(await screen.findByText(/still being read/)).toBeInTheDocument();
  });

  it("shows the other sheets by record, and lets a missing item be marked", async () => {
    signedInAs("analyst");
    const base = { sheetName: "Holders", accountCode: null, asOfDate: null, instrumentName: null, matchedInstrumentId: null, matchMethod: null, matchScore: null, candidates: null, decision: null, entityType: "holder", applyMissing: false };
    const rows = [
      { ...base, id: "h1", rowNumber: 2, changeType: "updated", naturalKey: "h-1", oldValues: { name: "Old Name", _record: "H-1" }, newValues: { name: "New Name", _record: "H-1" }, changedFields: ["name"] },
      { ...base, id: "h2", rowNumber: null, changeType: "missing", naturalKey: "h-2", oldValues: { name: "Gone Holder", _record: "H-2" }, newValues: null, changedFields: [] },
    ];
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok({ ...review, sheets: [{ sheetName: "Holders", added: 0, updated: 1, unchanged: 0, removed: 0, missing: 1 }] })]);
    server.on("GET /uploads/u1/changes", [200, ok(rows)]);
    server.on("POST /uploads/u1/missing/h2", [200, ok({ ...rows[1], applyMissing: true })]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText("H-1")).toBeInTheDocument();
    expect(screen.getByText("Old Name")).toBeInTheDocument();
    expect(screen.getByText("New Name")).toBeInTheDocument();
    const box = screen.getByRole("checkbox", { name: "Make inactive / archive H-2" });
    expect(box).not.toBeChecked(); // unticked by default
    fireEvent.click(box);
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/missing/h2")?.body).toEqual({ apply: true }),
    );
  });

  it("shows a PMS reported return as percentage points and as a fraction", async () => {
    signedInAs("analyst");
    const base = { sheetName: "PMS Summary", accountCode: null, asOfDate: null, instrumentName: null, matchedInstrumentId: null, matchMethod: null, matchScore: null, candidates: null, decision: null, entityType: "pms_summary", applyMissing: false };
    const rows = [
      { ...base, id: "p1", rowNumber: 2, changeType: "updated", naturalKey: "a|2026-12-01", oldValues: { return_reported: "10", _record: "ACC-1 · 2026-12-01" }, newValues: { return_reported: "12.5", _record: "ACC-1 · 2026-12-01" }, changedFields: ["return_reported"] },
      { ...base, id: "p2", rowNumber: 3, changeType: "added", naturalKey: "b|2026-12-01", oldValues: null, newValues: { return_reported: "0.5", total_value: "100", _record: "ACC-2 · 2026-12-01" }, changedFields: [] },
    ];
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok({ ...review, sheets: [{ sheetName: "PMS Summary", added: 1, updated: 1, unchanged: 0, removed: 0, missing: 0 }] })]);
    server.on("GET /uploads/u1/changes", [200, ok(rows)]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText("12.5% (0.125)")).toBeInTheDocument();
    expect(screen.getByText("10% (0.1)")).toBeInTheDocument(); // the old value, struck through
    expect(screen.getByText(/Return reported: 0\.5% \(0\.005\)/)).toBeInTheDocument();
  });

  it("shows what stands in the way of a commit, and commits when nothing does", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok(review)]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText("1 error(s) must be fixed in the file.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Commit" })).toBeDisabled();
  });

  it("asks before committing, naming the client, and says when the server refuses", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok({ ...review, blockers: [] })]);
    server.on("POST /uploads/u1/commit", [409, fail("Data changed since this review. Re-run the checks.")]);
    renderWithClient(<UploadProgress id="u1" />);
    const commitButton = await screen.findByRole("button", { name: "Commit" });
    await waitFor(() => expect(commitButton).toBeEnabled());
    fireEvent.click(commitButton);
    expect(await screen.findByText("Commit to Dummy Family (CCL-000001)?")).toBeInTheDocument();
    expect(screen.getByText(/2 accounts; total value 2,400 → 2,320\. Earlier/)).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Commit" }).at(-1) as HTMLElement);
    expect(await screen.findByText(/Data changed since this review/)).toBeInTheDocument();
  });

  it("counts an account with several dates once, at its latest date", async () => {
    signedInAs("analyst");
    const batches = [
      { ...review.batches[0], id: "n", asOfDate: "2026-11-30", valueBefore: "90000.0000", valueAfter: "110000.0000" },
      { ...review.batches[0], id: "o", asOfDate: "2026-10-31", valueBefore: "90000.0000", valueAfter: "100000.0000" },
    ];
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok({ ...review, batches, blockers: [] })]);
    renderWithClient(<UploadProgress id="u1" />);
    const commitButton = await screen.findByRole("button", { name: "Commit" });
    await waitFor(() => expect(commitButton).toBeEnabled());
    fireEvent.click(commitButton);
    expect(
      await screen.findByText(/1 account; total value 90,000 → 1,10,000 \(latest date of each account\)\./),
    ).toBeInTheDocument();
  });

  it("says when an upload was discarded automatically", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok({ ...upload, status: "discarded", expired: true })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    renderWithClient(<UploadProgress id="u1" />);
    expect(await screen.findByText(/left in review too long/)).toBeInTheDocument();
  });

  it("discards with an optional reason", async () => {
    signedInAs("analyst");
    server.on("GET /uploads/u1", [200, ok({ ...upload, errorCount: 0 })]);
    server.on("GET /uploads/u1/issues", [200, ok([])]);
    server.on("GET /uploads/u1/changes", [200, ok([])]);
    server.on("GET /uploads/u1/review", [200, ok(review)]);
    server.on("POST /uploads/u1/discard", [200, ok({ ...upload, status: "discarded" })]);
    renderWithClient(<UploadProgress id="u1" />);
    fireEvent.click(await screen.findByRole("button", { name: "Discard" }));
    fireEvent.change(await screen.findByLabelText("Reason (optional)"), { target: { value: "wrong file" } });
    fireEvent.click(screen.getAllByRole("button", { name: "Discard" }).at(-1) as HTMLElement);
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/uploads/u1/discard")?.body).toEqual({ reason: "wrong file" }),
    );
  });
});
