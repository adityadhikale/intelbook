"use client";

// Client views (PLAN.md M7, §15 screen 9): CREST's view on an instrument for this client,
// which overrides the firm view. A change makes a new view that replaces the current one, and
// the earlier views stay as history. The Equity sheet's CREST View column sets the same views.
import { useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  clientViewsCreateClientView,
  clientViewsRemoveClientView,
  clientViewsReplaceClientView,
  getClientViewsListClientViewsQueryKey,
  getFirmViewsListEffectiveViewsQueryKey,
  useClientViewsListClientViews,
  useFirmViewsListEffectiveViews,
} from "@/api/generated/intelbook";
import type { ClientViewCreate, ClientViewOut, ClientViewUpdate } from "@/api/generated/model";
import { InstrumentPicker } from "@/components/advisory/InstrumentPicker";
import { ArchiveDialog, FieldControl, RecordDialog } from "@/components/advisory/RecordDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { PRIORITY_LABEL, VIEW_LABEL, VIEW_OPTIONS, word } from "@/lib/advisory";
import { formatDate } from "@/lib/format";
import { rupees } from "@/lib/portfolio";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";

function AddDialog({ clientId, onClose, onDone }: { clientId: string; onClose: () => void; onDone: () => Promise<void> }) {
  const [v, setV] = useState({ instrumentId: "", view: "buy", rationale: "", effectiveFrom: "" });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (key: string) => (value: string) => setV((p) => ({ ...p, [key]: value }));

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!v.instrumentId) {
      setErrors({ instrumentId: "Search and choose the instrument." });
      return;
    }
    setErrors({});
    const body: ClientViewCreate = {
      instrumentId: v.instrumentId, view: v.view as ClientViewCreate["view"],
      ...(v.rationale.trim() ? { rationale: v.rationale.trim() } : {}),
      ...(v.effectiveFrom ? { effectiveFrom: v.effectiveFrom } : {}),
    };
    setBusy(true);
    setFailure(null);
    try {
      await clientViewsCreateClientView(clientId, body);
      await onDone();
    } catch (err) {
      setFailure(toApiError(err).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !busy ? onClose() : undefined)}>
      <DialogContent className="gap-5 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Add client view</DialogTitle>
          <DialogDescription>CREST&apos;s view on one instrument for this client. It overrides the firm view.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <InstrumentPicker value={v.instrumentId} onChange={set("instrumentId")} error={errors.instrumentId} />
            <FieldControl
              field={{ key: "view", label: "View", kind: "select", required: true, options: VIEW_OPTIONS }}
              value={v.view} onChange={set("view")}
            />
            <FieldControl
              field={{ key: "effectiveFrom", label: "Effective from (today if blank)", kind: "date" }}
              value={v.effectiveFrom} onChange={set("effectiveFrom")}
            />
            <FieldControl
              field={{ key: "rationale", label: "Rationale", kind: "area" }}
              value={v.rationale} onChange={set("rationale")}
            />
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

/** What CREST says on each holding of the client: the client view, or else the firm view. */
function EffectiveViews({ clientId }: { clientId: string }) {
  const q = useFirmViewsListEffectiveViews(clientId, { query: { meta: { silent: true } } });
  const rows = q.data?.data ?? [];
  const without = rows.filter((r) => !r.view).length;
  return (
    <section aria-label="In force on each holding" className="grid content-start gap-3">
      <div className="grid gap-0.5">
        <h2 className="text-base font-semibold">In force on each holding</h2>
        <p className="text-sm text-muted-foreground">
          A client view comes before the firm view.
          {without > 0 ? ` ${without} without a view.` : ""}
        </p>
      </div>
      {q.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading…</p>
      ) : q.isError ? (
        <p className="text-sm text-destructive" role="alert">This list could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No holdings and no views yet.</p>
      ) : (
        <div className="max-h-[60vh] overflow-auto rounded-lg border" tabIndex={0}>
          <table className="w-full border-collapse" aria-label="In force on each holding">
            <thead className="sticky top-0 bg-background">
              <tr className="border-b bg-muted/60">
                <th className={TH}>Instrument</th>
                <th className={`${TH} text-right`}>Value held</th>
                <th className={TH}>In force</th>
                <th className={TH}>Client view</th>
                <th className={TH}>Firm view</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.instrumentId} className="border-b last:border-0">
                  <td className={`${TD} font-medium`}>{r.instrumentName}</td>
                  <td className={`${TD} text-right tabular-nums`}>{r.heldValue === null ? "Not held" : rupees(r.heldValue)}</td>
                  <td className={TD}>
                    {r.view ? <Badge variant="outline" className="font-normal">{word(VIEW_LABEL, r.view)}</Badge> : "—"}
                    {r.source ? <span className="ml-2 text-xs text-muted-foreground">{r.source}</span> : null}
                    {r.differs ? <span className="ml-2 text-xs font-medium text-amber-700">Differs from the firm</span> : null}
                  </td>
                  <td className={TD}>{word(VIEW_LABEL, r.clientView)}</td>
                  <td className={TD}>
                    {word(VIEW_LABEL, r.firmView)}
                    {r.firmConviction ? <span className="ml-1 text-xs text-muted-foreground">({word(PRIORITY_LABEL, r.firmConviction).toLowerCase()} conviction)</span> : null}
                    {r.firmViewExpired ? <span className="ml-1 text-xs font-medium text-amber-700">expired</span> : null}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function ViewsTab({ clientId, canWrite }: { clientId: string; canWrite: boolean }) {
  const qc = useQueryClient();
  const [history, setHistory] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<ClientViewOut | null>(null);
  const [removing, setRemoving] = useState<ClientViewOut | null>(null);
  const q = useClientViewsListClientViews(
    clientId, history ? { includeHistory: true } : undefined, { query: { meta: { silent: true } } },
  );
  // The first key part is the address, so this refreshes the plain and the with-history lists.
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: [getClientViewsListClientViewsQueryKey(clientId)[0]] }),
      qc.invalidateQueries({ queryKey: getFirmViewsListEffectiveViewsQueryKey(clientId) }),
    ]);
  const rows = q.data?.data ?? [];

  return (
    <div className="grid gap-6">
      <section aria-label="Client views" className="grid content-start gap-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold">Client views</h2>
          <div className="flex items-center gap-3">
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />
              Show earlier views
            </label>
            {canWrite ? (
              <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
                <Plus className="size-4" />
                Add view
              </Button>
            ) : null}
          </div>
        </div>
        {q.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading…</p>
        ) : q.isError ? (
          <p className="text-sm text-destructive" role="alert">This list could not be loaded.</p>
        ) : rows.length === 0 ? (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
            No client views yet. Add one here, or fill the CREST View column on the Equity sheet.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full border-collapse" aria-label="Client views">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th className={TH}>Instrument</th>
                  <th className={TH}>View</th>
                  <th className={TH}>Since</th>
                  <th className={TH}>Source</th>
                  <th className={TH}>Rationale</th>
                  {canWrite ? <th className={TH}><span className="sr-only">Actions</span></th> : null}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id} className={`border-b last:border-0 ${r.isCurrent ? "" : "bg-muted/30 text-muted-foreground"}`}>
                    <td className={TD}>
                      <span className="font-medium">{r.instrumentName}</span>
                      {r.isin ? <span className="block text-xs text-muted-foreground">{r.isin}</span> : null}
                    </td>
                    <td className={TD}>
                      <Badge variant="outline" className="font-normal">{word(VIEW_LABEL, r.view)}</Badge>
                      {r.isCurrent ? null : <span className="ml-2 text-xs">{r.isRemoved ? "removed" : "replaced"}</span>}
                    </td>
                    <td className={TD}>{formatDate(r.effectiveFrom)}</td>
                    <td className={TD}>{r.fromUpload ? "Upload" : "Portal"}</td>
                    <td className={TD}><span className="block max-w-md whitespace-normal">{r.rationale ?? "—"}</span></td>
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
        {adding ? (
          <AddDialog clientId={clientId} onClose={() => setAdding(false)} onDone={async () => { await refresh(); setAdding(false); }} />
        ) : null}
        {editing ? (
          <RecordDialog
            title={`Change view on ${editing.instrumentName}`}
            description="Saves a new view that replaces this one. The earlier view stays in the history."
            fields={[
              { key: "view", label: "View", kind: "select", required: true, options: VIEW_OPTIONS },
              { key: "effectiveFrom", label: "Effective from (today if unchanged)", kind: "date" },
              { key: "rationale", label: "Rationale", kind: "area" },
            ]}
            initial={{ view: editing.view, effectiveFrom: "", rationale: editing.rationale ?? "" }}
            onClose={() => setEditing(null)}
            onSubmit={async (payload, reason) => {
              // A cleared date means "today": it is not sent as a change.
              const { effectiveFrom, ...rest } = payload;
              const body = { ...rest, ...(effectiveFrom ? { effectiveFrom } : {}), reason } as unknown as ClientViewUpdate;
              await clientViewsReplaceClientView(clientId, editing.id, body);
              await refresh();
              setEditing(null);
            }}
          />
        ) : null}
        {removing ? (
          <ArchiveDialog
            title={`Remove view on ${removing.instrumentName}`}
            description="The client goes back to the firm view. The view is kept in the history, marked removed."
            confirmLabel="Remove"
            onClose={() => setRemoving(null)}
            onConfirm={async (reason) => {
              await clientViewsRemoveClientView(clientId, removing.id, { reason });
              await refresh();
              setRemoving(null);
            }}
          />
        ) : null}
      </section>
      <EffectiveViews clientId={clientId} />
    </div>
  );
}
