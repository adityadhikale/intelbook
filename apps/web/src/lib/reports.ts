// Client reports (PLAN.md M10). The section keys and names are those of the API
// (apps/api/app/reports/content.py), which refuses a key it does not know.
import type { QueryClient } from "@tanstack/react-query";

import { reportsDownloadReport } from "@/api/generated/intelbook";
import type { ReportOut } from "@/api/generated/model";

export interface ReportSection {
  key: string;
  label: string;
  /** In every report: shown, but it cannot be left out. */
  always?: boolean;
  /** Ticked to start with. */
  usual?: boolean;
  /** Keeps no history: shows the day the report is made, whatever its date. */
  today?: boolean;
}

export const REPORT_SECTIONS: ReportSection[] = [
  { key: "cover", label: "Cover", always: true },
  { key: "summary", label: "Portfolio summary", usual: true },
  { key: "allocation", label: "Allocation", usual: true },
  { key: "holdings", label: "Holdings by account", usual: true },
  { key: "returns", label: "Returns against the benchmark" },
  { key: "views", label: "Advisory views and review notes", today: true },
  { key: "actions", label: "Action plan", today: true },
  { key: "plan_actual", label: "Allocation plan against actual" },
  { key: "data_requests", label: "Information still needed", today: true },
  { key: "memo", label: "Held outside CREST advice" },
  { key: "disclaimer", label: "Disclaimer", always: true },
];

export const FORMAT_LABEL: Record<ReportOut["format"], string> = { pdf: "PDF", xlsx: "Excel" };

export const STATUS_LABEL: Record<ReportOut["status"], string> = {
  queued: "Waiting",
  generating: "Being made",
  ready: "Ready",
  failed: "Failed",
};

export const isWorking = (r: Pick<ReportOut, "status">) => r.status === "queued" || r.status === "generating";

export const LIST_POLL_MS = 3000;
const LIST_POLL_FOR_MS = 10 * 60_000;

/**
 * How soon a list asks again: while a report asked for in the last ten minutes is being made.
 * An older one is waiting for a worker that is not running, so asking every 3 seconds is no use.
 */
export function listPoll(rows: ReportOut[] | undefined, now = Date.now()): number | false {
  const soon = rows?.some((r) => isWorking(r) && now - new Date(r.requestedAt).getTime() < LIST_POLL_FOR_MS);
  return soon ? LIST_POLL_MS : false;
}

/** Every list of reports (the archive and each client's) is asked again. */
export function refreshReportLists(queryClient: QueryClient): void {
  void queryClient.invalidateQueries({ predicate: (q) => String(q.queryKey[0]).endsWith("/reports") });
}

/**
 * Asks for a link and opens it, so the browser saves the file. Each call makes a new link, good
 * for 60 minutes, and is audited; the link is not kept. Throws an ApiError when refused.
 */
export async function downloadReport(id: string): Promise<string> {
  const { url, filename } = (await reportsDownloadReport(id)).data;
  const link = document.createElement("a");
  link.href = url;
  // On the same site a refused link is then a failed download, not a page of its own. Browsers
  // ignore this for another site's links (a cloud file store).
  link.download = filename;
  link.rel = "noreferrer";
  document.body.appendChild(link);
  link.click();
  link.remove();
  return filename;
}
