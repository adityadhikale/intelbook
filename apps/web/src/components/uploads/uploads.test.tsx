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
  uploadedBy: "Dummy Analyst",
  uploadedAt: "2026-12-17T06:00:00Z",
  processedAt: "2026-12-17T06:00:05Z",
  failureDetail: null,
  dataVersion: 1,
};
const issues = [
  { id: "i1", code: "E-102", level: "error", sheetName: "Accounts", rowNumber: null, columnName: null, message: "Sheet 'Accounts' is missing.", acknowledged: false },
  { id: "i2", code: "W-001", level: "warning", sheetName: null, rowNumber: null, columnName: null, message: "This exact file was uploaded on 01-Dec-2026 06:00 UTC by Dummy Analyst.", acknowledged: false },
];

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
    expect(screen.getByText(/12 rows read · 1 warnings · 1 errors/)).toBeInTheDocument();
    expect(await screen.findByText("Sheet 'Accounts' is missing.")).toBeInTheDocument();
    expect(screen.getByText(/This exact file was uploaded/)).toBeInTheDocument();
    expect(screen.getByText(/cannot be committed/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to the client" })).toHaveAttribute("href", "/clients/c1");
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
