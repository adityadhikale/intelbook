"use client";

// Admin → Audit log (PLAN.md M11, §23.2): search by user, event, record, client and date, see
// what changed, and export the matches as CSV (the export is itself audited).
import { Download } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import {
  useAdminAuditAuditOptions,
  useAdminAuditSearchAudit,
  useAdminListUsers,
} from "@/api/generated/intelbook";
import type { AuditEntryOut } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { downloadAuditCsv, fieldChanges, readable } from "@/lib/audit";
import { formatDateTime } from "@/lib/format";
import { toApiError } from "@/services/api";

const PAGE_SIZE = 50;
const ALL = "all";
const FIRST_DAY = "2000-01-01";
const LAST_DAY = "2100-12-31";
/** Empty, or a whole date: while a year is typed the field gives years such as 0002. */
const complete = (day: string) => day === "" || (day >= FIRST_DAY && day <= LAST_DAY);
const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

interface Filters {
  user: string;
  event: string;
  record: string;
  client: string;
  from: string;
  to: string;
  /** One record, from "All events of this record". */
  entity: { id: string; name: string } | null;
  /** A user who is not in the list any more, from "All events by this user". */
  deletedUser: string | null;
}
const NONE: Filters = { user: ALL, event: ALL, record: ALL, client: "", from: "", to: "", entity: null, deletedUser: null };

function who(entry: AuditEntryOut): string {
  return entry.userName ?? (entry.userId ? "Deleted user" : "System");
}

export function AuditLog() {
  const [filters, setFilters] = useState<Filters>(NONE);
  const [clientCode, setClientCode] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<AuditEntryOut | null>(null);
  const [exporting, setExporting] = useState(false);

  // The Client ID is searched once typing stops.
  useEffect(() => {
    const t = setTimeout(() => setClientCode(filters.client.trim()), 400);
    return () => clearTimeout(t);
  }, [filters.client]);

  const set = (change: Partial<Filters>) => {
    setFilters((f) => ({ ...f, ...change }));
    setPage(1);
  };

  const typing = !complete(filters.from) || !complete(filters.to);
  const wrongDates = !typing && Boolean(filters.from && filters.to && filters.from > filters.to);
  const badDates = typing || wrongDates;
  const params = {
    user_id: filters.deletedUser ?? (filters.user === ALL ? undefined : filters.user),
    event_type: filters.event === ALL ? undefined : filters.event,
    entity_type: filters.record === ALL ? undefined : filters.record,
    entity_id: filters.entity?.id,
    client_code: clientCode || undefined,
    date_from: filters.from || undefined,
    date_to: filters.to || undefined,
  };
  const users = useAdminListUsers();
  const options = useAdminAuditAuditOptions();
  const query = useAdminAuditSearchAudit(
    { ...params, page, page_size: PAGE_SIZE },
    // Always asked again on opening the page, so an action just taken is there.
    { query: { enabled: !badDates, staleTime: 0 } },
  );
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtered = Object.values(params).some(Boolean);

  async function exportCsv() {
    setExporting(true);
    try {
      toast.success(`${await downloadAuditCsv(params)} downloaded.`);
      void query.refetch(); // the export is now an event too
    } catch (e) {
      toast.error(toApiError(e).message);
    } finally {
      setExporting(false);
    }
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Audit log</h1>
        <Button
          variant="outline"
          onClick={() => void exportCsv()}
          // Not while the typed Client ID is still to be applied: the file must match the screen.
          disabled={exporting || !query.isSuccess || total === 0 || badDates || clientCode !== filters.client.trim()}
        >
          <Download className="size-4" />
          {exporting ? "Preparing…" : "Export CSV"}
        </Button>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Select value={filters.user} onValueChange={(user) => set({ user, deletedUser: null })}>
          <SelectTrigger aria-label="User" className="w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All users</SelectItem>
            {(users.data?.data ?? []).map((u) => (<SelectItem key={u.id} value={u.id}>{u.fullName}</SelectItem>))}
          </SelectContent>
        </Select>
        <Select value={filters.event} onValueChange={(event) => set({ event })}>
          <SelectTrigger aria-label="Event" className="w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All events</SelectItem>
            {(options.data?.data.eventTypes ?? []).map((e) => (<SelectItem key={e} value={e}>{readable(e)}</SelectItem>))}
          </SelectContent>
        </Select>
        <Select value={filters.record} onValueChange={(record) => set({ record })}>
          <SelectTrigger aria-label="Record type" className="w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All record types</SelectItem>
            {(options.data?.data.entityTypes ?? []).map((e) => (<SelectItem key={e} value={e}>{readable(e)}</SelectItem>))}
          </SelectContent>
        </Select>
        <Input aria-label="Client ID" placeholder="Client ID" className="w-32" value={filters.client}
          maxLength={20} onChange={(e) => set({ client: e.target.value })} />
        <Input aria-label="From date" type="date" className="w-38" min={FIRST_DAY} max={LAST_DAY}
          value={filters.from} onChange={(e) => set({ from: e.target.value })} />
        <span aria-hidden="true" className="text-sm text-muted-foreground">to</span>
        <Input aria-label="To date" type="date" className="w-38" min={FIRST_DAY} max={LAST_DAY}
          value={filters.to} onChange={(e) => set({ to: e.target.value })} />
        {filtered || filters.client ? (
          <Button variant="ghost" size="sm" onClick={() => set(NONE)}>Clear</Button>
        ) : null}
      </div>
      {filters.deletedUser ? (
        <p className="text-sm text-muted-foreground">Showing a deleted user: {filters.deletedUser}</p>
      ) : null}
      {filters.entity ? (
        <p className="text-sm text-muted-foreground">Showing one record: {filters.entity.name}</p>
      ) : null}

      {wrongDates ? (
        <p className="text-sm text-destructive" role="alert">The start date is after the end date.</p>
      ) : typing ? (
        <p className="text-sm text-muted-foreground" role="status">Enter a full date from 2000 to 2100.</p>
      ) : query.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading events…</p>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">The audit log could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {filtered ? "No event matches these filters." : "No events yet."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Time</th>
                <th scope="col" className={TH}>Event</th>
                <th scope="col" className={TH}>User</th>
                <th scope="col" className={TH}>Record</th>
                <th scope="col" className={TH}>Client</th>
                <th scope="col" className={TH}>Reason</th>
                <th scope="col" className={TH}><span className="sr-only">Details</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((entry) => (
                <tr key={entry.id} className="border-b last:border-0">
                  <td className={`${TD} tabular-nums`}>{formatDateTime(entry.eventTime)}</td>
                  <td className={`${TD} font-medium`}>{readable(entry.eventType)}</td>
                  <td className={TD}>{who(entry)}</td>
                  <td className={`${TD} text-muted-foreground`}>{readable(entry.entityType)}</td>
                  <td className={`${TD} tabular-nums`}>{entry.clientCode ?? "—"}</td>
                  <td className={`${TD} max-w-[20rem] truncate text-muted-foreground`}>{entry.reason ?? "—"}</td>
                  <td className={`${TD} text-right`}>
                    <Button variant="ghost" size="sm" onClick={() => setOpen(entry)}
                      aria-label={`Details of ${readable(entry.eventType)}, ${formatDateTime(entry.eventTime)}`}>
                      Details
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {query.isSuccess && !badDates && total > 0 ? (
        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString("en-IN")} {total === 1 ? "event" : "events"} · Page {page} of {pages}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>Next</Button>
          </div>
        </div>
      ) : null}

      <EntryDialog
        entry={open}
        onClose={() => setOpen(null)}
        onUser={(entry) => {
          setOpen(null);
          set(entry.userName ? { ...NONE, user: entry.userId as string } : { ...NONE, deletedUser: entry.userId });
        }}
        onRecord={(entry) => {
          setOpen(null);
          const name = `${readable(entry.entityType)} ${entry.entityId}`;
          set({ ...NONE, entity: { id: entry.entityId as string, name } });
        }}
      />
    </div>
  );
}

function EntryDialog({
  entry,
  onClose,
  onUser,
  onRecord,
}: {
  entry: AuditEntryOut | null;
  onClose: () => void;
  onUser: (entry: AuditEntryOut) => void;
  onRecord: (entry: AuditEntryOut) => void;
}) {
  if (!entry) return null;
  const changes = fieldChanges(entry.before, entry.after);
  const facts: [string, string | null][] = [
    ["Client", entry.clientCode],
    ["Reason", entry.reason],
    ["Record ID", entry.entityId],
    ["Upload ID", entry.batchId],
    ["IP address", entry.ipAddress],
    ["Browser", entry.userAgent],
    ["Request ID", entry.requestId],
  ];
  return (
    <Dialog open onOpenChange={(o) => (o ? undefined : onClose())}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{readable(entry.eventType)}</DialogTitle>
          <DialogDescription>
            {who(entry)} · {formatDateTime(entry.eventTime)} · {readable(entry.entityType)}
          </DialogDescription>
        </DialogHeader>
        <dl className="grid grid-cols-[7rem_1fr] gap-x-3 gap-y-1 text-sm">
          {facts.filter(([, value]) => value).map(([name, value]) => (
            <div key={name} className="contents">
              <dt className="text-muted-foreground">{name}</dt>
              <dd className="break-words">{value}</dd>
            </div>
          ))}
        </dl>
        {changes.length > 0 ? (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full border-collapse text-sm">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th scope="col" className={TH}>Field</th>
                  <th scope="col" className={TH}>Before</th>
                  <th scope="col" className={TH}>After</th>
                </tr>
              </thead>
              <tbody>
                {changes.map((c) => (
                  <tr key={c.field} className="border-b align-top last:border-0">
                    <th scope="row" className="px-3 py-2 text-left font-normal text-muted-foreground">{readable(c.field)}</th>
                    <td className="px-3 py-2 break-all whitespace-pre-wrap">{c.before}</td>
                    <td className={`px-3 py-2 break-all whitespace-pre-wrap ${c.changed ? "font-medium" : ""}`}>{c.after}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
        <div className="flex flex-wrap gap-2">
          {entry.entityId ? (
            <Button variant="outline" size="sm" onClick={() => onRecord(entry)}>All events of this record</Button>
          ) : null}
          {entry.userId ? (
            <Button variant="outline" size="sm" onClick={() => onUser(entry)}>All events by this user</Button>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
