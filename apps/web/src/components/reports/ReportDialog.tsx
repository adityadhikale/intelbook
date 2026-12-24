"use client";

// Generate report (PLAN.md M10, Journey 5): date, format and sections, then each file as the
// worker makes it. Rendered only while open, so it always starts fresh.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type FormEvent } from "react";

import { useReportsGenerateReport, useReportsGetReport } from "@/api/generated/intelbook";
import type { ReportOut } from "@/api/generated/model";
import { todayInIndia } from "@/components/clients/NewClientDialog";
import { ClientPicker, type PickedClient } from "@/components/reports/ClientPicker";
import { DownloadReport } from "@/components/reports/DownloadReport";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatDate } from "@/lib/format";
import { validDate } from "@/lib/portfolio";
import { FORMAT_LABEL, isWorking, refreshReportLists, REPORT_SECTIONS, STATUS_LABEL } from "@/lib/reports";
import { toApiError } from "@/services/api";

export const REPORT_POLL_MS = 2000;
export const REPORT_GIVE_UP_MS = 5 * 60_000;
const FORMATS: ReportOut["format"][] = ["pdf", "xlsx"];

function Tick({ label, checked, disabled, onChange }: {
  label: string;
  checked: boolean;
  disabled?: boolean;
  onChange?: (checked: boolean) => void;
}) {
  return (
    <label className={`flex items-center gap-2 text-sm ${disabled ? "text-muted-foreground" : ""}`}>
      <input type="checkbox" className="size-4 accent-primary" checked={checked} disabled={disabled}
        onChange={(e) => onChange?.(e.target.checked)} />
      {label}
    </label>
  );
}

export function ReportDialog({
  client,
  asOf,
  onClose,
}: {
  /** The client the report is for; left out to choose one here. */
  client?: PickedClient;
  /** The date the client page shows, when it is not today. */
  asOf?: string;
  onClose: () => void;
}) {
  const uid = useId();
  const today = todayInIndia();
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState<PickedClient | null>(client ?? null);
  const [date, setDate] = useState(asOf && asOf <= today ? asOf : "");
  const dateField = useRef<HTMLInputElement>(null);
  const [formats, setFormats] = useState<ReportOut["format"][]>(["pdf"]);
  const [sections, setSections] = useState(() => REPORT_SECTIONS.filter((s) => s.always || s.usual).map((s) => s.key));
  const [problem, setProblem] = useState<string | null>(null);
  const ask = useReportsGenerateReport({
    mutation: { meta: { silent: true }, onSuccess: () => refreshReportLists(queryClient) },
  });
  const made = ask.data?.data;
  const failure = problem ?? (ask.isError ? toApiError(ask.error).message : null);
  const showsToday = REPORT_SECTIONS.some((s) => s.today && sections.includes(s.key));

  function submit(e: FormEvent) {
    e.preventDefault();
    // Asked of the field itself: a browser sends no event for a date that is only partly typed.
    const partDate = dateField.current?.validity.badInput ?? false;
    const wrong = !picked
      ? "Choose the client."
      : partDate || (date !== "" && !validDate(date))
        ? "Enter a full date, or clear it to use the latest holdings."
        : date > today
          ? "The report date cannot be in the future."
          : formats.length === 0
            ? "Choose PDF, Excel or both."
            : null;
    setProblem(wrong);
    if (wrong || !picked) return;
    ask.mutate({ clientId: picked.id, data: { formats, sections, ...(date ? { reportDate: date } : {}) } });
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !ask.isPending ? onClose() : undefined)}>
      <DialogContent className="max-h-[90vh] gap-5 overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Generate report</DialogTitle>
          <DialogDescription>
            {made
              ? "You can close this window. This request is listed in Reports."
              : client
                ? `${client.name} · ${client.clientCode}`
                : "For one client, from the holdings in IntelBook."}
          </DialogDescription>
        </DialogHeader>
        {made ? (
          <>
            <ul className="grid gap-2">
              {made.map((r) => (<MadeReport key={r.id} first={r} />))}
            </ul>
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose}>Close</Button>
            </DialogFooter>
          </>
        ) : (
          <form onSubmit={submit} noValidate className="grid gap-4">
            {client ? null : (
              <div className="grid gap-1.5">
                {picked ? <span className="text-sm font-medium">Client</span> : <Label htmlFor={`${uid}-client`}>Client</Label>}
                <ClientPicker id={`${uid}-client`} value={picked} onChange={setPicked} />
              </div>
            )}
            <div className="grid gap-1.5">
              <Label htmlFor={`${uid}-date`}>Report date</Label>
              <Input ref={dateField} id={`${uid}-date`} type="date" className="w-44" max={today} value={date}
                aria-describedby={`${uid}-date-help`}
                onChange={(e) => setDate(e.target.value)} />
              <p id={`${uid}-date-help`} className="text-xs text-muted-foreground">
                Leave empty for the date of the latest holdings.
              </p>
            </div>
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-sm font-medium">Format</legend>
              <div className="flex gap-6">
                {FORMATS.map((f) => (
                  <Tick key={f} label={FORMAT_LABEL[f]} checked={formats.includes(f)}
                    onChange={(on) => setFormats((all) => FORMATS.filter((x) => (x === f ? on : all.includes(x))))} />
                ))}
              </div>
            </fieldset>
            <fieldset className="grid gap-2">
              <legend className="mb-1.5 text-sm font-medium">Sections</legend>
              <div className="grid gap-2 sm:grid-cols-2">
                {REPORT_SECTIONS.map((s) => (
                  <Tick key={s.key} label={s.always ? `${s.label} (always included)` : s.label}
                    checked={sections.includes(s.key)} disabled={s.always}
                    onChange={(on) =>
                      setSections((all) =>
                        REPORT_SECTIONS.map((x) => x.key).filter((k) => (k === s.key ? on : all.includes(k))))} />
                ))}
              </div>
              {showsToday ? (
                <p className="text-xs text-muted-foreground">
                  Views and review notes, the action plan and information still needed show how things stand
                  today, whatever the report date.
                </p>
              ) : null}
            </fieldset>
            {failure ? <p className="text-sm text-destructive" role="alert">{failure}</p> : null}
            <DialogFooter>
              <Button type="button" variant="outline" onClick={onClose} disabled={ask.isPending}>Cancel</Button>
              <Button type="submit" disabled={ask.isPending}>{ask.isPending ? "Sending…" : "Generate"}</Button>
            </DialogFooter>
          </form>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** One file being made: asks every 2 seconds until it is ready or has failed, or 5 minutes pass. */
function MadeReport({ first }: { first: ReportOut }) {
  const queryClient = useQueryClient();
  const [slow, setSlow] = useState(false);
  const query = useReportsGetReport(first.id, {
    query: {
      meta: { silent: true },
      retry: false,
      refetchIntervalInBackground: true, // the file is usually ready while another tab is open
      refetchInterval: (q) => (slow || !isWorking(q.state.data?.data ?? first) ? false : REPORT_POLL_MS),
    },
  });
  const report = query.data?.data ?? first;
  const working = isWorking(report);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), REPORT_GIVE_UP_MS);
    return () => clearTimeout(t);
  }, []);
  useEffect(() => {
    if (!working) refreshReportLists(queryClient);
  }, [working, queryClient]);

  return (
    <li className="flex items-center justify-between gap-3 rounded-lg border p-3">
      <div className="grid gap-0.5">
        <span className="text-sm font-medium">
          {FORMAT_LABEL[report.format]} · {formatDate(report.reportDate)}
        </span>
        <span role="status" className={`text-sm ${report.status === "failed" ? "text-destructive" : "text-muted-foreground"}`}>
          {report.status === "failed"
            ? (report.failureDetail ?? "The report could not be made.")
            : !working
              ? report.isDraft ? "Ready. Marked as a draft: the disclaimer is not approved yet." : "Ready"
              : slow
                ? "This is taking longer than usual. It will be in Reports when it is ready."
                : query.isError
                  ? "The status could not be loaded. Trying again…"
                  : `${STATUS_LABEL[report.status]}…`}
        </span>
      </div>
      {report.status === "ready" ? <DownloadReport report={report} /> : null}
    </li>
  );
}
