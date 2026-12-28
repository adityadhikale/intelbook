"use client";

// The holdings of an account as of its latest current snapshot (PLAN.md §15 screen 6, Journey 6).
// Analyst and Admin edit a line, add one or remove one, each with a reason. Nothing is changed
// in place: every change saves a new version of the snapshot, which shows in the timeline below.
import { useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  holdingLinesAddHoldingLine,
  holdingLinesRemoveHoldingLine,
  holdingLinesUpdateHoldingLine,
  useInstrumentsListInstruments,
  useSnapshotsGetSnapshot,
  useSnapshotsSnapshotTimeline,
} from "@/api/generated/intelbook";
import type { HoldingLineCreate, HoldingLineUpdate, SnapshotLineOut } from "@/api/generated/model";
import {
  ArchiveDialog, FieldControl, RecordDialog, type FieldDef, type Values,
} from "@/components/advisory/RecordDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { usePermissions } from "@/hooks/usePermissions";
import { plain } from "@/lib/advisory";
import { formatDate, formatNumber } from "@/lib/format";
import { ApiError, toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";
const NUM = `${TD} text-right tabular-nums`;
const ADVISED = [{ value: "true", label: "Advised" }, { value: "false", label: "Memo (not advised)" }];

const isRupees = (l: SnapshotLineOut) => l.currency === "INR" || l.sourceSheet === "Cash & Others";

function editFields(line: SnapshotLineOut): FieldDef[] {
  return [
    { key: "quantity", label: "Quantity", kind: "text", required: true },
    { key: "avgCost", label: "Average cost", kind: "text" },
    { key: "invested", label: `Invested (${line.currency})`, kind: "text" },
    { key: "marketValue", label: `Market value (${line.currency})`, kind: "text", required: true },
    ...(isRupees(line) ? [] : [{ key: "fxRate", label: "FX rate to INR", kind: "text" } as FieldDef]),
    { key: "isAdvised", label: "Advised", kind: "select", required: true, options: ADVISED },
  ];
}

const editValues = (l: SnapshotLineOut): Values => ({
  quantity: plain(l.quantity), avgCost: plain(l.avgCost), invested: plain(l.investedNative),
  marketValue: plain(l.marketValueNative), fxRate: plain(l.fxRate), isAdvised: String(l.isAdvised),
});

/** The text fields hold decimals; an unparseable one is refused here rather than by the server. */
function badNumber(payload: Record<string, string | null>): string | null {
  for (const [key, value] of Object.entries(payload)) {
    if (key === "isAdvised" || value === null) continue;
    if (!/^-?\d+(\.\d+)?$/.test(value)) return "Enter numbers such as 125.5, with no commas.";
  }
  return null;
}

function AddDialog({
  accountId, advised, hasHoldings, onClose, onDone,
}: {
  accountId: string;
  advised: boolean;
  hasHoldings: boolean;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const [search, setSearch] = useState("");
  const found = useInstrumentsListInstruments(
    { q: search.trim(), page_size: 20 },
    { query: { enabled: search.trim().length >= 2, meta: { silent: true } } },
  );
  const [v, setV] = useState<Values>({
    instrumentId: "", quantity: "", avgCost: "", invested: "", marketValue: "", currency: "INR",
    fxRate: "", isAdvised: String(advised), asOfDate: "", reason: "",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: string) => (value: string) => setV((p) => ({ ...p, [key]: value }));
  const foreign = v.currency.trim().toUpperCase() !== "INR";
  const choices = (found.data?.data ?? []).map((i) => ({
    value: i.id, label: i.isin ? `${i.name} (${i.isin})` : i.name,
  }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const bad: Record<string, string> = {};
    if (!v.instrumentId) bad.instrumentId = "Search and choose the instrument.";
    if (!v.quantity.trim()) bad.quantity = "This is required.";
    if (!v.marketValue.trim()) bad.marketValue = "This is required.";
    if (foreign && !v.fxRate.trim()) bad.fxRate = "A foreign amount needs an FX rate.";
    if (!hasHoldings && !v.asOfDate) bad.asOfDate = "Give the as-of date.";
    if (v.reason.trim().length < 3) bad.reason = "Give a reason of at least 3 characters.";
    for (const key of ["quantity", "avgCost", "invested", "marketValue", "fxRate"]) {
      if (v[key].trim() && !/^-?\d+(\.\d+)?$/.test(v[key].trim())) bad[key] = "Enter a number such as 125.5.";
    }
    setErrors(bad);
    if (Object.keys(bad).length > 0) return;
    const body: HoldingLineCreate = {
      instrumentId: v.instrumentId, quantity: v.quantity.trim(), marketValue: v.marketValue.trim(),
      currency: v.currency.trim().toUpperCase() || "INR", isAdvised: v.isAdvised === "true",
      reason: v.reason.trim(),
      ...(v.avgCost.trim() ? { avgCost: v.avgCost.trim() } : {}),
      ...(v.invested.trim() ? { invested: v.invested.trim() } : {}),
      ...(foreign ? { fxRate: v.fxRate.trim() } : {}),
      ...(v.asOfDate ? { asOfDate: v.asOfDate } : {}),
    };
    setBusy(true);
    setFailure(null);
    try {
      await holdingLinesAddHoldingLine(accountId, body);
      await onDone();
    } catch (err) {
      setFailure(toApiError(err).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !busy ? onClose() : undefined)}>
      <DialogContent className="max-h-[90vh] gap-5 overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Add holding</DialogTitle>
          <DialogDescription>
            Adds the line to a new version of this account&apos;s holdings. The instrument must already be in the
            instrument master.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <FieldControl
              field={{ key: "instrument-search", label: "Find instrument (name, ISIN or symbol)", kind: "text", wide: true }}
              value={search}
              onChange={setSearch}
            />
            <FieldControl
              field={{
                key: "instrumentId", label: "Instrument", kind: "select", required: true, wide: true,
                options: choices, blank: "Choose…",
              }}
              value={v.instrumentId}
              onChange={set("instrumentId")}
              error={errors.instrumentId}
            />
            <FieldControl field={{ key: "quantity", label: "Quantity", kind: "text", required: true }} value={v.quantity} onChange={set("quantity")} error={errors.quantity} />
            <FieldControl field={{ key: "avgCost", label: "Average cost", kind: "text" }} value={v.avgCost} onChange={set("avgCost")} error={errors.avgCost} />
            <FieldControl field={{ key: "invested", label: "Invested (optional)", kind: "text" }} value={v.invested} onChange={set("invested")} error={errors.invested} />
            <FieldControl field={{ key: "marketValue", label: "Market value", kind: "text", required: true }} value={v.marketValue} onChange={set("marketValue")} error={errors.marketValue} />
            <FieldControl field={{ key: "currency", label: "Currency", kind: "text" }} value={v.currency} onChange={set("currency")} />
            {foreign ? (
              <FieldControl field={{ key: "fxRate", label: "FX rate to INR", kind: "text", required: true }} value={v.fxRate} onChange={set("fxRate")} error={errors.fxRate} />
            ) : null}
            <FieldControl field={{ key: "isAdvised", label: "Advised", kind: "select", required: true, options: ADVISED }} value={v.isAdvised} onChange={set("isAdvised")} />
            {hasHoldings ? null : (
              <FieldControl field={{ key: "asOfDate", label: "As-of date", kind: "date", required: true }} value={v.asOfDate} onChange={set("asOfDate")} error={errors.asOfDate} />
            )}
          </div>
          <FieldControl field={{ key: "add-reason", label: "Reason", kind: "text", required: true, wide: true }} value={v.reason} onChange={set("reason")} error={errors.reason} />
          {failure ? <p className="text-sm text-destructive" role="alert">{failure}</p> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy}>Add holding</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function HoldingsSection({ accountId, advised }: { accountId: string; advised: boolean }) {
  const { can } = usePermissions();
  const qc = useQueryClient();
  const canEdit = can("edit_in_portal");
  const timeline = useSnapshotsSnapshotTimeline(accountId, { query: { meta: { silent: true } } });
  const versions = timeline.data?.data ?? [];
  // The newest date that has a current version; the timeline is newest first.
  const current = versions.find((s) => s.status === "current");
  const detail = useSnapshotsGetSnapshot(current?.id ?? "", { query: { enabled: !!current, meta: { silent: true } } });
  const lines = detail.data?.data?.lines ?? [];
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<SnapshotLineOut | null>(null);
  const [removing, setRemoving] = useState<SnapshotLineOut | null>(null);
  // The holdings feed the snapshot lists and the client's valuation and consolidated screens.
  const refresh = () =>
    qc.invalidateQueries({
      predicate: (q) => /\/(snapshots|valuation|consolidated)\b/.test(String(q.queryKey[0])),
    });

  return (
    <section className="grid content-start gap-2" aria-label="Holdings">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          Holdings
          {current ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground">
              as of {formatDate(current.asOfDate)} · version {current.versionNum} · values as entered
            </span>
          ) : null}
        </h2>
        {canEdit ? (
          <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add holding
          </Button>
        ) : null}
      </div>
      {timeline.isLoading || (current && detail.isLoading) ? (
        <p className="text-sm text-muted-foreground" role="status">Loading holdings…</p>
      ) : !current ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No holdings yet.</p>
      ) : lines.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          This version holds no lines.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse" aria-label="Current holdings">
            <thead>
              <tr className="border-b bg-muted/60">
                <th className={TH}>Instrument</th>
                <th className={`${TH} text-right`}>Quantity</th>
                <th className={`${TH} text-right`}>Avg cost</th>
                <th className={`${TH} text-right`}>Invested (INR)</th>
                <th className={`${TH} text-right`}>Value (INR)</th>
                <th className={`${TH} text-right`}>Unrealised P&amp;L (INR)</th>
                <th className={TH}>Status</th>
                {canEdit ? <th className={TH}><span className="sr-only">Actions</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.id} className="border-b last:border-0">
                  <td className={TD}>
                    <span className="font-medium">{l.instrumentName}</span>
                    {l.isin ? <span className="block text-xs text-muted-foreground">{l.isin}</span> : null}
                  </td>
                  <td className={NUM}>{formatNumber(l.quantity, 4)}</td>
                  <td className={NUM}>{l.avgCost === null ? "—" : formatNumber(l.avgCost, 4)}</td>
                  <td className={NUM}>{l.investedInr === null ? "—" : formatNumber(l.investedInr)}</td>
                  <td className={NUM}>{formatNumber(l.marketValueInr)}</td>
                  <td className={NUM}>{l.unrealisedPnlInr === null ? "—" : formatNumber(l.unrealisedPnlInr)}</td>
                  <td className={TD}>
                    <Badge variant="outline" className="font-normal">{l.isAdvised ? "Advised" : "Memo"}</Badge>
                  </td>
                  {canEdit ? (
                    <td className={`${TD} whitespace-nowrap`}>
                      <Button size="icon-sm" variant="ghost" aria-label={`Edit ${l.instrumentName}`} onClick={() => setEditing(l)}>
                        <Pencil className="size-4" />
                      </Button>
                      <Button size="icon-sm" variant="ghost" aria-label={`Remove ${l.instrumentName}`} onClick={() => setRemoving(l)}>
                        <Trash2 className="size-4" />
                      </Button>
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {adding ? (
        <AddDialog
          accountId={accountId} advised={advised} hasHoldings={!!current}
          onClose={() => setAdding(false)}
          onDone={async () => { await refresh(); setAdding(false); }}
        />
      ) : null}
      {editing ? (
        <RecordDialog
          title={`Edit ${editing.instrumentName}`}
          description="Saves a new version of the holdings with this change. The old version is kept."
          fields={editFields(editing)}
          initial={editValues(editing)}
          onClose={() => setEditing(null)}
          onSubmit={async (payload, reason) => {
            const problem = badNumber(payload);
            if (problem) throw new ApiError(problem, 400);
            const { isAdvised, ...rest } = payload;
            const body = {
              ...rest, ...(isAdvised !== undefined ? { isAdvised: isAdvised === "true" } : {}), reason,
            } as unknown as HoldingLineUpdate;
            await holdingLinesUpdateHoldingLine(editing.id, body);
            await refresh();
            setEditing(null);
          }}
        />
      ) : null}
      {removing ? (
        <ArchiveDialog
          title={`Remove ${removing.instrumentName}`}
          description="Saves a new version of the holdings without this line. The old version is kept."
          confirmLabel="Remove"
          onClose={() => setRemoving(null)}
          onConfirm={async (reason) => {
            await holdingLinesRemoveHoldingLine(removing.id, { reason });
            await refresh();
            setRemoving(null);
          }}
        />
      ) : null}
    </section>
  );
}
