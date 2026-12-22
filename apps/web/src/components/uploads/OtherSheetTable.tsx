"use client";

// The changes of a sheet that is not holdings (Client, Holders, Accounts, Products & Fees, PMS
// Summary, Cash Flows): one line per record, what changed (old struck through, new beside it),
// and for an item missing from the file a box to make it inactive / archive it on commit
// (PLAN.md §10.3). Unticked by default.
import { useQueryClient } from "@tanstack/react-query";

import { getUploadsListChangesQueryKey, useUploadsTickMissing } from "@/api/generated/intelbook";
import type { UploadChangeOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatReturn } from "@/lib/format";
import { toApiError } from "@/services/api";

const KIND_LABEL: Record<string, string> = {
  added: "Added",
  updated: "Updated",
  unchanged: "Unchanged",
  missing: "Missing",
};
const LABEL = (key: string) => key.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());
// The record as the person wrote it (the matching key is lower-cased).
const record = (c: UploadChangeOut): string => {
  const values = (c.newValues ?? c.oldValues ?? {}) as Record<string, unknown>;
  return typeof values._record === "string" ? values._record : (c.naturalKey ?? "").split("|").join(" · ");
};

function show(value: unknown, key?: string): string {
  if (key === "return_reported") return formatReturn(value); // percentage points, both forms
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  return String(value);
}

function Details({ change }: { change: UploadChangeOut }) {
  const next = (change.newValues ?? {}) as Record<string, unknown>;
  const old = (change.oldValues ?? {}) as Record<string, unknown>;
  if (change.changeType === "updated") {
    return (
      <ul className="grid gap-0.5 text-xs">
        {change.changedFields.map((f) => (
          <li key={f}>
            <span className="text-muted-foreground">{LABEL(f)}: </span>
            <del title="Previous value" className="text-muted-foreground">{show(old[f], f)}</del>{" "}
            <ins title="New value" className="no-underline font-medium">{show(next[f], f)}</ins>
          </li>
        ))}
      </ul>
    );
  }
  const shown = change.changeType === "missing" ? old : next;
  const entries = Object.entries(shown).filter(([k]) => !k.startsWith("_")).slice(0, 6);
  if (change.changeType === "unchanged" || entries.length === 0) return <span className="text-xs text-muted-foreground">—</span>;
  return (
    <span className="text-xs text-muted-foreground">
      {entries.map(([k, v]) => `${LABEL(k)}: ${show(v, k)}`).join(" · ")}
    </span>
  );
}

function MissingBox({ uploadId, change }: { uploadId: string; change: UploadChangeOut }) {
  const queryClient = useQueryClient();
  const tick = useUploadsTickMissing();
  const label = `Make inactive / archive ${record(change)}`;
  return (
    <div className="grid gap-0.5">
      <label className="flex w-fit items-center gap-2 text-xs">
        <input
          type="checkbox"
          aria-label={label}
          checked={change.applyMissing}
          disabled={tick.isPending}
          onChange={async (e) => {
            try {
              await tick.mutateAsync({ uploadId, changeId: change.id, data: { apply: e.target.checked } });
              await queryClient.invalidateQueries({ queryKey: getUploadsListChangesQueryKey(uploadId) });
            } catch {
              /* shown below */
            }
          }}
        />
        Make inactive / archive
      </label>
      {tick.isError ? <span role="alert" className="text-xs text-destructive">{toApiError(tick.error).message}</span> : null}
    </div>
  );
}

export function OtherSheetTable({ uploadId, rows }: { uploadId: string; rows: UploadChangeOut[] }) {
  return (
    <div className="overflow-x-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>Row</TableHead>
            <TableHead>Record</TableHead>
            <TableHead>Change</TableHead>
            <TableHead>Details</TableHead>
            <TableHead>When committed</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((c) => (
            <TableRow key={c.id}>
              <TableCell className="tabular-nums">{c.rowNumber ?? "—"}</TableCell>
              <TableCell className="font-medium">{record(c) || "—"}</TableCell>
              <TableCell>
                <Badge variant="outline" className="font-normal">{KIND_LABEL[c.changeType] ?? c.changeType}</Badge>
              </TableCell>
              <TableCell><Details change={c} /></TableCell>
              <TableCell>
                {c.changeType === "missing" ? (
                  <MissingBox uploadId={uploadId} change={c} />
                ) : (
                  <span className="text-xs text-muted-foreground">
                    {c.changeType === "added" ? "Will be added" : c.changeType === "updated" ? "Will be updated" : "No change"}
                  </span>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}
