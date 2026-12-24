"use client";

// Reports (PLAN.md §15 screen 17): generate one, and the archive across clients with filters.
// The client filter is in the address (?client=<id>), so the client page can link to it.
import { FileText } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { useClientsGetClient, useReportsListReports } from "@/api/generated/intelbook";
import type { ReportOut, ReportsListReportsParams } from "@/api/generated/model";
import { ClientPicker } from "@/components/reports/ClientPicker";
import { ReportDialog } from "@/components/reports/ReportDialog";
import { ReportsTable } from "@/components/reports/ReportsTable";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { FORMAT_LABEL, LIST_POLL_MS, listPoll, STATUS_LABEL } from "@/lib/reports";
import { toApiError } from "@/services/api";

const PAGE_SIZE = 50;
const ALL = "all";
const FIRST_DAY = "2000-01-01";
const LAST_DAY = "2100-12-31";
const UUID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;
/** Empty, or a whole date: while a year is typed the field gives years such as 0002. */
const complete = (day: string) => day === "" || (day >= FIRST_DAY && day <= LAST_DAY);
const NONE = { from: "", to: "", format: ALL, status: ALL };

/** The filters of a request, without its page, to compare two requests. */
const filtersOf = (asked: ReportsListReportsParams | undefined) =>
  JSON.stringify([asked?.client_id, asked?.format, asked?.status, asked?.date_from, asked?.date_to]);

export function ReportsArchive() {
  const router = useRouter();
  const asked = useSearchParams().get("client") ?? "";
  const clientId = UUID.test(asked) ? asked : "";
  const [filters, setFilters] = useState(NONE);
  const [page, setPage] = useState(1);
  const [generating, setGenerating] = useState(false);
  // For a minute after the dialog closes the list keeps asking: with a filter on, the new report
  // may not be among the rows until it is ready.
  const [watchUntil, setWatchUntil] = useState(0);
  useEffect(() => setPage(1), [clientId]);

  const set = (change: Partial<typeof NONE>) => {
    setFilters((f) => ({ ...f, ...change }));
    setPage(1);
  };
  const setClient = (id: string | null) => router.replace(id ? `/reports?client=${id}` : "/reports");

  const typing = !complete(filters.from) || !complete(filters.to);
  const wrongDates = !typing && Boolean(filters.from && filters.to && filters.from > filters.to);
  const client = useClientsGetClient(clientId, { query: { enabled: clientId !== "", meta: { silent: true } } });
  const c = clientId ? client.data?.data : undefined;
  // A client that cannot be loaded still shows as a filter, so it can be cleared.
  const chosen = c
    ? { id: c.id, name: c.name, clientCode: c.clientCode }
    : clientId
      ? { id: clientId, name: client.isError ? "Unknown client" : "Loading…", clientCode: "" }
      : null;

  const params = {
    client_id: clientId || undefined,
    format: filters.format === ALL ? undefined : (filters.format as ReportOut["format"]),
    status: filters.status === ALL ? undefined : (filters.status as ReportOut["status"]),
    date_from: filters.from || undefined,
    date_to: filters.to || undefined,
  };
  const query = useReportsListReports(
    { ...params, page, page_size: PAGE_SIZE },
    {
      query: {
        enabled: !typing && !wrongDates,
        meta: { silent: true },
        staleTime: 0,
        // The rows stay while the next page loads, so the page buttons keep the keyboard focus.
        // Not when a filter changes: the old rows and count would be another question's answer.
        placeholderData: (previous, last) =>
          filtersOf(last?.queryKey[1] as ReportsListReportsParams | undefined) === filtersOf(params) ? previous : undefined,
        refetchInterval: (q) => (Date.now() < watchUntil ? LIST_POLL_MS : listPoll(q.state.data?.data)),
      },
    },
  );
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtered = Object.values(params).some(Boolean);

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Reports</h1>
        <Button onClick={() => setGenerating(true)}>
          <FileText className="size-4" />
          Generate report
        </Button>
      </div>

      <div className="flex flex-wrap items-end gap-x-3 gap-y-2">
        <div className="grid w-72 gap-1">
          {chosen ? (
            <span className="text-xs font-medium text-muted-foreground">Client</span>
          ) : (
            <label htmlFor="report-client" className="text-xs font-medium text-muted-foreground">Client</label>
          )}
          <ClientPicker id="report-client" value={chosen} onChange={(next) => setClient(next?.id ?? null)} />
        </div>
        <div className="grid gap-1">
          <label htmlFor="report-from" className="text-xs font-medium text-muted-foreground">Report date from</label>
          <Input id="report-from" type="date" className="w-38" min={FIRST_DAY} max={LAST_DAY}
            value={filters.from} onChange={(e) => set({ from: e.target.value })} />
        </div>
        <div className="grid gap-1">
          <label htmlFor="report-to" className="text-xs font-medium text-muted-foreground">Report date to</label>
          <Input id="report-to" type="date" className="w-38" min={FIRST_DAY} max={LAST_DAY}
            value={filters.to} onChange={(e) => set({ to: e.target.value })} />
        </div>
        <Choice label="Format" value={filters.format} options={FORMAT_LABEL} onChange={(format) => set({ format })} />
        <Choice label="Status" value={filters.status} options={STATUS_LABEL} onChange={(status) => set({ status })} />
        {filtered ? (
          <Button
            variant="ghost"
            onClick={() => {
              set(NONE);
              if (clientId) setClient(null);
            }}
          >
            Clear
          </Button>
        ) : null}
      </div>

      {wrongDates ? (
        <p className="text-sm text-destructive" role="alert">The start date is after the end date.</p>
      ) : typing ? (
        <p className="text-sm text-muted-foreground" role="status">Enter a full date from 2000 to 2100.</p>
      ) : !query.data && query.isError ? (
        <p className="text-sm text-destructive" role="alert">{toApiError(query.error).message}</p>
      ) : !query.data ? (
        <p className="text-sm text-muted-foreground" role="status">Loading reports…</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {filtered ? "No report matches these filters." : "No reports yet."}
        </p>
      ) : (
        <div aria-busy={query.isPlaceholderData} className={query.isPlaceholderData ? "opacity-60" : undefined}>
          <ReportsTable rows={rows} clients />
        </div>
      )}

      {query.data && !typing && !wrongDates && total > 0 ? (
        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString("en-IN")} {total === 1 ? "report" : "reports"} · Page {page} of {pages}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
          </div>
        </div>
      ) : null}

      {generating ? (
        <ReportDialog
          onClose={() => {
            setGenerating(false);
            setWatchUntil(Date.now() + 60_000);
          }}
        />
      ) : null}
    </div>
  );
}

function Choice({ label, value, options, onChange }: {
  label: string;
  value: string;
  options: Record<string, string>;
  onChange: (value: string) => void;
}) {
  const id = `report-${label.toLowerCase()}`;
  return (
    <div className="grid gap-1">
      <label htmlFor={id} className="text-xs font-medium text-muted-foreground">{label}</label>
      <Select value={value} onValueChange={onChange}>
        <SelectTrigger id={id} className="w-36"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All</SelectItem>
          {Object.entries(options).map(([key, text]) => (<SelectItem key={key} value={key}>{text}</SelectItem>))}
        </SelectContent>
      </Select>
    </div>
  );
}
