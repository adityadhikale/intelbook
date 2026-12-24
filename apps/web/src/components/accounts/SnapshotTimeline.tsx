"use client";

// Snapshot versions of an account (PLAN.md §15 screen 6, Journey 7): every version with its
// date, source and totals; the lines of one version; the difference between two versions; and,
// for an Admin, restoring an old version as a new one with a reason. Nothing is ever deleted.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  useSnapshotsGetSnapshot,
  useSnapshotsRestoreSnapshot,
  useSnapshotsSnapshotDiff,
  useSnapshotsSnapshotTimeline,
} from "@/api/generated/intelbook";
import type { SnapshotOut } from "@/api/generated/model";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { usePermissions } from "@/hooks/usePermissions";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { toApiError } from "@/services/api";

const STATUS: Record<string, string> = { current: "Current", superseded: "Replaced", rolled_back: "Rolled back" };
const SOURCE: Record<string, string> = { template: "Template", portal: "Portal", migration: "Migration", statement: "Statement" };
const CHANGE: Record<string, string> = { added: "Added", removed: "Removed", changed: "Changed", unchanged: "Unchanged" };
const FIELD: Record<string, string> = {
  quantity: "Quantity", avgCost: "Average cost", priceNative: "Price", investedInr: "Invested", unrealisedPnlInr: "Unrealised P&L", marketValueNative: "Value (own currency)",
  marketValueInr: "Value", currency: "Currency", fxRate: "FX rate", isAdvised: "Advised",
  notes: "Notes", sourceText: "Source", realisedPnlReported: "Realised P&L",
};

const name = (s: SnapshotOut) => `${formatDate(s.asOfDate)} v${s.versionNum}`;

function Lines({ id }: { id: string }) {
  const q = useSnapshotsGetSnapshot(id, { query: { meta: { silent: true } } });
  const lines = q.data?.data?.lines ?? [];
  if (q.isLoading) return <p role="status" className="text-sm text-muted-foreground">Loading lines…</p>;
  return (
    <table className="w-full text-sm" aria-label="Lines of this version">
      <thead>
        <tr className="text-left text-xs text-muted-foreground">
          <th className="py-1">Instrument</th><th>Quantity</th><th>Invested (INR)</th><th>Value (INR)</th>
        </tr>
      </thead>
      <tbody>
        {lines.map((l) => (
          <tr key={l.id} className="border-t">
            <td className="py-1">{l.instrumentName}</td>
            <td className="tabular-nums">{formatNumber(l.quantity, 4)}</td>
            <td className="tabular-nums">{l.investedInr === null ? "—" : formatNumber(l.investedInr)}</td>
            <td className="tabular-nums">{formatNumber(l.marketValueInr)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function Diff({ from, to }: { from: string; to: string }) {
  const q = useSnapshotsSnapshotDiff({ from, to }, { query: { meta: { silent: true } } });
  const d = q.data?.data;
  if (q.isLoading) return <p role="status" className="text-sm text-muted-foreground">Comparing…</p>;
  if (!d) return <p role="alert" className="text-sm text-destructive">The versions could not be compared.</p>;
  return (
    <div className="grid gap-2">
      <p className="text-sm">Comparing {name(d.from)} with {name(d.to)}</p>
      <table className="w-full text-sm" aria-label="Differences">
        <thead>
          <tr className="text-left text-xs text-muted-foreground">
            <th className="py-1">Instrument</th><th>Change</th><th>What changed</th>
          </tr>
        </thead>
        <tbody>
          {d.rows.map((r) => (
            <tr key={r.rowKey} className="border-t align-top">
              <td className="py-1">{r.instrumentName}</td>
              <td>{CHANGE[r.changeType] ?? r.changeType}</td>
              <td>
                {r.changedFields.length === 0
                  ? "—"
                  : r.changedFields.map((f) => (
                      <div key={f}>
                        {FIELD[f] ?? f.replace(/[A-Z]/g, (c) => ` ${c.toLowerCase()}`)}: {String(r.before?.[f] ?? "—")} → {String(r.after?.[f] ?? "—")}
                      </div>
                    ))}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SnapshotTimeline({ accountId }: { accountId: string }) {
  const { role } = usePermissions();
  const queryClient = useQueryClient();
  const q = useSnapshotsSnapshotTimeline(accountId, { query: { meta: { silent: true } } });
  const restore = useSnapshotsRestoreSnapshot();
  const [viewing, setViewing] = useState<string | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [comparing, setComparing] = useState<[string, string] | null>(null);
  const [target, setTarget] = useState<SnapshotOut | null>(null);
  const [reason, setReason] = useState("");
  const versions = q.data?.data ?? [];

  function toggle(id: string) {
    setComparing(null);
    setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(-2)));
  }
  function compare() {
    const [a, b] = picked.map((id) => versions.find((v) => v.id === id)).filter((v): v is SnapshotOut => !!v);
    if (!a || !b) return;
    const older = a.asOfDate === b.asOfDate ? a.versionNum < b.versionNum : a.asOfDate < b.asOfDate;
    setComparing(older ? [a.id, b.id] : [b.id, a.id]);
  }
  async function doRestore() {
    if (!target) return;
    try {
      await restore.mutateAsync({ snapshotId: target.id, data: { reason: reason.trim() } });
    } catch {
      await queryClient.invalidateQueries(); // the list may have changed: show what is true now
      setPicked([]);
      setComparing(null);
      return;
    }
    setTarget(null);
    setReason("");
    setPicked([]);
    setComparing(null);
    setViewing(null);
    await queryClient.invalidateQueries();
  }

  return (
    <section className="grid gap-3" aria-label="Snapshot versions">
      <h2 className="text-base font-semibold">Snapshot versions</h2>
      {q.isLoading ? (
        <p role="status" className="text-sm text-muted-foreground">Loading versions…</p>
      ) : versions.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No versions yet.</p>
      ) : (
        <>
          <table className="w-full text-sm">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="py-1">Compare</th><th>Date</th><th>Version</th><th>Status</th><th>Source</th>
                <th>Lines</th><th>Value (INR)</th><th>Saved</th><th><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {versions.map((v) => (
                <tr key={v.id} className="border-t">
                  <td className="py-1">
                    <input
                      type="checkbox"
                      aria-label={`Compare ${name(v)}`}
                      checked={picked.includes(v.id)}
                      onChange={() => toggle(v.id)}
                    />
                  </td>
                  <td>{formatDate(v.asOfDate)}</td>
                  <td>{v.versionNum}</td>
                  <td><Badge variant={v.status === "current" ? "default" : "outline"} className="font-normal">{STATUS[v.status] ?? v.status}</Badge></td>
                  <td>{SOURCE[v.source] ?? v.source}</td>
                  <td className="tabular-nums">{v.lineCount}</td>
                  <td className="tabular-nums">{v.marketValueInr === null ? "—" : formatNumber(v.marketValueInr)}</td>
                  <td>{v.committedAt ? `${formatDateTime(v.committedAt)}${v.committedBy ? ` · ${v.committedBy}` : ""}` : "—"}</td>
                  <td className="flex gap-2 py-1">
                    <Button size="sm" variant="outline" aria-label={`View ${name(v)}`} onClick={() => setViewing(viewing === v.id ? null : v.id)}>
                      {viewing === v.id ? "Hide" : "View"}
                    </Button>
                    {role === "admin" && v.status !== "current" ? (
                      <Button size="sm" variant="outline" aria-label={`Restore ${name(v)}`} onClick={() => { restore.reset(); setReason(""); setTarget(v); }}>
                        Restore
                      </Button>
                    ) : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <div>
            <Button variant="outline" disabled={picked.length !== 2} onClick={compare}>Compare selected</Button>
            {picked.length !== 2 ? <span className="ml-3 text-xs text-muted-foreground">Tick two versions to compare them.</span> : null}
          </div>
          {viewing ? <Lines id={viewing} /> : null}
          {comparing ? <Diff from={comparing[0]} to={comparing[1]} /> : null}
        </>
      )}

      <AlertDialog open={target !== null} onOpenChange={(open) => (open || restore.isPending ? undefined : setTarget(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{target ? `Restore ${name(target)}?` : "Restore"}</AlertDialogTitle>
            <AlertDialogDescription>
              A new version is created as a copy of this one. Nothing is deleted, and the version now current is kept as an earlier version.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <Input aria-label="Reason" placeholder="Reason (required)" maxLength={1000} value={reason} onChange={(e) => setReason(e.target.value)} />
          {restore.error ? <p role="alert" className="text-sm text-destructive">{toApiError(restore.error).message}</p> : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={restore.isPending}>Cancel</AlertDialogCancel>
            <Button disabled={restore.isPending || reason.trim().length < 3} onClick={() => void doRestore()}>
              Restore version
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
