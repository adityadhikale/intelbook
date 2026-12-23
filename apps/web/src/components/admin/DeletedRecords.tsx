"use client";

// Admin → Restore (PLAN.md M11, §22.5): the soft-deleted records, and bringing one back with a
// reason. The API checks what must be live first and says so when a restore is refused.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { toast } from "sonner";

import { useAdminRestoreListDeleted, useAdminRestoreRestoreRecord } from "@/api/generated/intelbook";
import {
  AdminRestoreListDeletedEntityType as KINDS,
  type DeletedRecordOut,
  type RestoreRecordBodyEntityType,
} from "@/api/generated/model";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { readable } from "@/lib/audit";
import { formatDateTime } from "@/lib/format";
import { toApiError } from "@/services/api";

const PAGE_SIZE = 50;
const ALL = "all";
const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

type Kind = keyof typeof KINDS;

export function DeletedRecords() {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<Kind | typeof ALL>(ALL);
  const [page, setPage] = useState(1);
  const [target, setTarget] = useState<DeletedRecordOut | null>(null);
  const [reason, setReason] = useState("");
  const restore = useAdminRestoreRestoreRecord({ mutation: { meta: { silent: true } } }); // shown in the dialog
  const query = useAdminRestoreListDeleted(
    { entity_type: kind === ALL ? undefined : kind, page, page_size: PAGE_SIZE },
    { query: { staleTime: 0, meta: { silent: true } } }, // a record deleted a moment ago is there
  );
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  // Records restored here or by someone else may leave the page behind the last one.
  if (query.isSuccess && page > pages) setPage(pages);

  async function doRestore() {
    if (!target) return;
    try {
      const done = await restore.mutateAsync({
        data: {
          entityType: target.entityType as RestoreRecordBodyEntityType,
          id: target.id,
          reason: reason.trim(),
        },
      });
      toast.success(done.message);
    } catch {
      // The dialog says why and keeps the reason typed; the list may have changed meanwhile.
      void query.refetch();
      return;
    }
    setTarget(null);
    await queryClient.invalidateQueries(); // the record is back on every screen that shows it
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold">Restore</h1>
        <p className="text-sm text-muted-foreground">
          Deleted records are kept and can be brought back. Restoring a client also brings back everything under it.
          Earlier holdings are restored from Snapshot versions on the account page.
        </p>
      </div>

      <div>
        <Select value={kind} onValueChange={(value) => { setKind(value as Kind | typeof ALL); setPage(1); }}>
          <SelectTrigger aria-label="Record type" className="w-52"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All record types</SelectItem>
            {Object.values(KINDS).map((k) => (<SelectItem key={k} value={k}>{readable(k)}</SelectItem>))}
          </SelectContent>
        </Select>
      </div>

      {query.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading deleted records…</p>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">The deleted records could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {kind === ALL ? "Nothing is deleted." : "No deleted record of this type."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Type</th>
                <th scope="col" className={TH}>Record</th>
                <th scope="col" className={TH}>Client</th>
                <th scope="col" className={TH}>Deleted</th>
                <th scope="col" className={TH}>By</th>
                <th scope="col" className={TH}>Reason</th>
                <th scope="col" className={TH}><span className="sr-only">Restore</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={`${r.entityType}-${r.id}`} className="border-b last:border-0">
                  <td className={`${TD} text-muted-foreground`}>{readable(r.entityType)}</td>
                  <td className={`${TD} max-w-[22rem] truncate font-medium`} title={r.label}>{r.label}</td>
                  <td className={`${TD} max-w-[16rem] truncate`}>
                    {r.clientCode ? `${r.clientCode} ${r.clientName ?? ""}` : "—"}
                    {r.clientDeleted && r.entityType !== "client" ? (
                      <span className="text-muted-foreground"> (client deleted)</span>
                    ) : null}
                  </td>
                  <td className={`${TD} tabular-nums`}>{r.deletedAt ? formatDateTime(r.deletedAt) : "—"}</td>
                  <td className={TD}>{r.deletedByName ?? "—"}</td>
                  <td className={`${TD} max-w-[18rem] truncate text-muted-foreground`} title={r.deletedReason ?? undefined}>
                    {r.deletedReason ?? "—"}
                  </td>
                  <td className={`${TD} text-right`}>
                    <Button variant="outline" size="sm" aria-label={`Restore ${readable(r.entityType)} ${r.label}`}
                      onClick={() => { restore.reset(); setReason(""); setTarget(r); }}>
                      Restore
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {query.isSuccess && total > 0 ? (
        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString("en-IN")} {total === 1 ? "record" : "records"} · Page {page} of {pages}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
            <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage(page + 1)}>Next</Button>
          </div>
        </div>
      ) : null}

      <AlertDialog open={target !== null} onOpenChange={(open) => (open || restore.isPending ? undefined : setTarget(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{target ? `Restore ${target.label}?` : "Restore"}</AlertDialogTitle>
            <AlertDialogDescription>
              {target?.entityType === "client"
                ? "The client comes back with everything that was under it when it was deleted."
                : "The record comes back as it was when it was deleted."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <Input aria-label="Reason" placeholder="Reason (required)" maxLength={1000} value={reason}
            onChange={(e) => setReason(e.target.value)} />
          {restore.error ? (
            <p role="alert" className="text-sm text-destructive">{toApiError(restore.error).message}</p>
          ) : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={restore.isPending}>Cancel</AlertDialogCancel>
            <Button disabled={restore.isPending || reason.trim().length < 3} onClick={() => void doRestore()}>
              {restore.isPending ? "Restoring…" : "Restore"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
