"use client";

// Firm views (PLAN.md M7): CREST's own view on an instrument, for every client without a view
// of their own. A change makes a new view that replaces the current one; the earlier views stay
// as history. Analysts and Admins write.
import { useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import {
  firmViewsCreateFirmView, firmViewsRemoveFirmView, firmViewsReplaceFirmView,
  useFirmViewsListFirmViews,
} from "@/api/generated/intelbook";
import type { FirmViewCreate, FirmViewOut, FirmViewUpdate } from "@/api/generated/model";
import { InstrumentPicker } from "@/components/advisory/InstrumentPicker";
import { ArchiveDialog, FieldControl, RecordDialog, type FieldDef } from "@/components/advisory/RecordDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { PRIORITY_LABEL, PRIORITY_OPTIONS, VIEW_LABEL, VIEW_OPTIONS, plain, word } from "@/lib/advisory";
import { formatDate, formatNumber } from "@/lib/format";
import { refreshViewsAndConcentration } from "@/lib/refresh";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";

const FIELDS: FieldDef[] = [
  { key: "view", label: "View", kind: "select", required: true, options: VIEW_OPTIONS },
  { key: "conviction", label: "Conviction", kind: "select", options: PRIORITY_OPTIONS, blank: "Not set" },
  { key: "targetPrice", label: "Target price", kind: "text" },
  { key: "tags", label: "Tags (separated by commas)", kind: "text" },
  { key: "effectiveFrom", label: "Effective from (today if blank)", kind: "date" },
  { key: "expiresOn", label: "Expires on", kind: "date" },
  { key: "rationale", label: "Rationale", kind: "area" },
];

/** "1,20,000" as the API reads it. */
const plainPrice = (text: string) => text.replace(/[,\s]/g, "");
const tagList = (text: string | null) => (text ?? "").split(",").map((t) => t.trim()).filter(Boolean);

function AddDialog({ onClose, onDone }: { onClose: () => void; onDone: () => Promise<void> }) {
  const [instrumentId, setInstrumentId] = useState("");
  const [v, setV] = useState<Record<string, string>>(
    Object.fromEntries(FIELDS.map((f) => [f.key, f.key === "view" ? "buy" : ""])),
  );
  const [missing, setMissing] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    setMissing(!instrumentId);
    if (!instrumentId) return;
    const { tags, ...rest } = v;
    const filled = Object.fromEntries(Object.entries(rest).map(([k, x]) => [k, x.trim()]).filter(([, x]) => x));
    if (filled.targetPrice) filled.targetPrice = plainPrice(filled.targetPrice);
    const body = { instrumentId, ...filled, ...(tags.trim() ? { tags: tagList(tags) } : {}) };
    setBusy(true);
    setFailure(null);
    try {
      await firmViewsCreateFirmView(body as unknown as FirmViewCreate);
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
          <DialogTitle>Add firm view</DialogTitle>
          <DialogDescription>CREST&apos;s view for every client who has no client view on the instrument.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <InstrumentPicker value={instrumentId} onChange={setInstrumentId} error={missing ? "Search and choose the instrument." : undefined} />
            {FIELDS.map((f) => (
              <FieldControl key={f.key} field={f} value={v[f.key]} onChange={(x) => setV((p) => ({ ...p, [f.key]: x }))} />
            ))}
          </div>
          {failure ? <p className="text-sm text-destructive" role="alert">{failure}</p> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy}>Add view</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function Target({ v }: { v: FirmViewOut }) {
  if (!v.targetPrice) return <>—</>;
  // The target and the latest price are in the instrument's own currency.
  const gap = v.isCurrent && v.latestPrice && Number(v.latestPrice) > 0 ? (Number(v.targetPrice) / Number(v.latestPrice) - 1) * 100 : null;
  return (
    <>
      {v.currency} {formatNumber(v.targetPrice, 2)}
      {gap !== null ? (
        <span className="block text-xs text-muted-foreground" title={`Latest price of ${formatDate(v.latestPriceDate)}`}>
          {gap > 0 ? "+" : ""}{formatNumber(gap, 1)}% from {formatNumber(v.latestPrice, 2)}
        </span>
      ) : null}
    </>
  );
}

export function FirmViews({ canWrite }: { canWrite: boolean }) {
  const qc = useQueryClient();
  const [history, setHistory] = useState(false);
  const [find, setFind] = useState("");
  const [only, setOnly] = useState("");
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<FirmViewOut | null>(null);
  const [removing, setRemoving] = useState<FirmViewOut | null>(null);
  const q = useFirmViewsListFirmViews(history ? { includeHistory: true } : undefined, { query: { meta: { silent: true } } });
  const refresh = () => refreshViewsAndConcentration(qc);
  const all = q.data?.data ?? [];
  const wanted = find.trim().toLowerCase();
  const rows = all.filter(
    (r) => (!only || r.view === only) &&
      (!wanted || [r.instrumentName, r.isin ?? "", r.sector ?? "", ...r.tags].some((t) => t.toLowerCase().includes(wanted))),
  );

  return (
    <section aria-label="Firm views" className="grid content-start gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <Input aria-label="Find in firm views" placeholder="Name, ISIN, sector or tag" value={find}
            onChange={(e) => setFind(e.target.value)} className="h-9 w-60" autoComplete="off" />
          <select aria-label="Show view" value={only} onChange={(e) => setOnly(e.target.value)} className="h-9 rounded-md border bg-background px-2 text-sm">
            <option value="">All views</option>
            {VIEW_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />
            Show earlier views
          </label>
        </div>
        {canWrite ? (
          <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add view
          </Button>
        ) : null}
      </div>
      {q.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading…</p>
      ) : q.isError ? (
        <p className="text-sm text-destructive" role="alert">This list could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {all.length === 0 ? "No firm views yet." : "No firm view matches."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse" aria-label="Firm views">
            <thead>
              <tr className="border-b bg-muted/60">
                <th className={TH}>Instrument</th>
                <th className={TH}>View</th>
                <th className={TH}>Conviction</th>
                <th className={`${TH} text-right`}>Target price</th>
                <th className={TH}>Since</th>
                <th className={TH}>Expires</th>
                <th className={TH}>Rationale</th>
                {canWrite ? <th className={TH}><span className="sr-only">Actions</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id} className={`border-b last:border-0 ${r.isCurrent ? "" : "bg-muted/30 text-muted-foreground"}`}>
                  <td className={TD}>
                    <Link href={`/instruments/${r.instrumentId}`} className="font-medium underline-offset-2 hover:underline">{r.instrumentName}</Link>
                    <span className="block text-xs text-muted-foreground">{[r.sector, ...r.tags].filter(Boolean).join(" · ")}</span>
                  </td>
                  <td className={TD}>
                    <Badge variant="outline" className="font-normal">{word(VIEW_LABEL, r.view)}</Badge>
                    {r.isCurrent ? null : <span className="ml-2 text-xs">{r.isRemoved ? "removed" : "replaced"}</span>}
                  </td>
                  <td className={TD}>{word(PRIORITY_LABEL, r.conviction)}</td>
                  <td className={`${TD} text-right tabular-nums`}><Target v={r} /></td>
                  <td className={`${TD} whitespace-nowrap`}>
                    {formatDate(r.effectiveFrom)}
                    {r.createdByName ? <span className="block text-xs text-muted-foreground">{r.createdByName}</span> : null}
                  </td>
                  <td className={`${TD} whitespace-nowrap ${r.isCurrent && r.isExpired ? "font-medium text-amber-700" : ""}`}>
                    {r.expiresOn ? formatDate(r.expiresOn) : "—"}{r.isCurrent && r.isExpired ? " (expired)" : ""}
                  </td>
                  <td className={TD}><span className="block max-w-xs whitespace-normal">{r.rationale ?? "—"}</span></td>
                  {canWrite ? (
                    <td className={`${TD} whitespace-nowrap`}>
                      {r.isCurrent ? (
                        <>
                          <Button size="icon-sm" variant="ghost" aria-label={`Change view on ${r.instrumentName}`} onClick={() => setEditing(r)}>
                            <Pencil className="size-4" />
                          </Button>
                          <Button size="icon-sm" variant="ghost" aria-label={`Remove view on ${r.instrumentName}`} onClick={() => setRemoving(r)}>
                            <Trash2 className="size-4" />
                          </Button>
                        </>
                      ) : null}
                    </td>
                  ) : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {adding ? <AddDialog onClose={() => setAdding(false)} onDone={async () => { await refresh(); setAdding(false); }} /> : null}
      {editing ? (
        <RecordDialog
          title={`Change view on ${editing.instrumentName}`}
          description="Saves a new view that replaces this one. The earlier view stays in the history."
          fields={FIELDS}
          initial={{
            view: editing.view, conviction: editing.conviction ?? "", targetPrice: plain(editing.targetPrice),
            tags: editing.tags.join(", "), effectiveFrom: "",
            // A date that has passed cannot be kept: the new view starts today.
            expiresOn: editing.isExpired ? "" : (editing.expiresOn ?? ""),
            rationale: editing.rationale ?? "",
          }}
          onClose={() => setEditing(null)}
          onSubmit={async (payload, reason) => {
            const body = {
              ...(editing.isExpired ? { expiresOn: null } : {}),
              ...payload,
              ...(payload.targetPrice ? { targetPrice: plainPrice(payload.targetPrice) } : {}),
              ...("tags" in payload ? { tags: tagList(payload.tags) } : {}),
              reason,
            };
            await firmViewsReplaceFirmView(editing.id, body as unknown as FirmViewUpdate);
            await refresh();
            setEditing(null);
          }}
        />
      ) : null}
      {removing ? (
        <ArchiveDialog
          title={`Remove view on ${removing.instrumentName}`}
          description="Clients without a view of their own then have no view on it. The view is kept in the history, marked removed."
          confirmLabel="Remove"
          onClose={() => setRemoving(null)}
          onConfirm={async (reason) => {
            await firmViewsRemoveFirmView(removing.id, { reason });
            await refresh();
            setRemoving(null);
          }}
        />
      ) : null}
    </section>
  );
}
