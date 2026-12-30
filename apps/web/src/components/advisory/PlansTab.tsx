"use client";

// Allocation plans (PLAN.md §15 screen 9): a plan is one name on one date with versions.
// Changing a plan's lines saves a new version and keeps the old one; notes and status change
// in place. Analyst and Admin write.
import { useQueryClient } from "@tanstack/react-query";
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  advisoryArchiveAllocationPlan,
  advisoryCreateAllocationPlan,
  advisoryUpdateAllocationPlan,
  getAdvisoryListAllocationPlansQueryKey,
  getBoardsActivePlansVsActualQueryKey,
  useAdvisoryListAllocationPlans,
  useBoardsPlanVsActual,
  useProductsListProducts,
} from "@/api/generated/intelbook";
import type { PlanCreate, PlanLineBody, PlanLineOut, PlanOut, PlanUpdate } from "@/api/generated/model";
import { PlanActualTable } from "@/components/advisory/PlanActual";
import { HistoryButton } from "@/components/advisory/StatusHistory";
import { ArchiveDialog, FieldControl } from "@/components/advisory/RecordDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import {
  LINE_STATUS_OPTIONS, LINE_TYPE_LABEL, LINE_TYPE_OPTIONS, PLAN_STATUS_LABEL, PLAN_STATUS_OPTIONS,
  LINE_STATUS_LABEL, plain, word,
} from "@/lib/advisory";
import { formatDate } from "@/lib/format";
import { ASSET_CLASS_LABEL, percent, rupees } from "@/lib/portfolio";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";
const CONTROL = "h-9 w-full rounded-md border bg-background px-2 text-sm";

interface LineState {
  target: string; // "ac:equity" or "pr:<product id>"
  targetPct: string;
  targetAmountInr: string;
  expectedReturnPct: string;
  lineType: string;
  status: string;
  // Not edited here: carried through so saving does not drop them.
  keep: Pick<PlanLineBody, "holderId" | "accountId" | "deploymentTimeline" | "deployByDate" | "notes">;
}

const blankLine = (): LineState => ({
  target: "", targetPct: "", targetAmountInr: "", expectedReturnPct: "", lineType: "",
  status: "planned", keep: {},
});

const fromLine = (l: PlanLineOut): LineState => ({
  target: l.productId ? `pr:${l.productId}` : `ac:${l.assetClass ?? ""}`,
  targetPct: plain(l.targetPct), targetAmountInr: plain(l.targetAmountInr),
  expectedReturnPct: plain(l.expectedReturnPct), lineType: l.lineType ?? "", status: l.status,
  keep: {
    holderId: l.holderId, accountId: l.accountId, deploymentTimeline: l.deploymentTimeline,
    deployByDate: l.deployByDate, notes: l.notes,
  },
});

const toBody = (l: LineState): PlanLineBody => ({
  ...(l.target.startsWith("pr:") ? { productId: l.target.slice(3) } : { assetClass: l.target.slice(3) }),
  ...(l.targetPct.trim() ? { targetPct: l.targetPct.trim() } : {}),
  ...(l.targetAmountInr.trim() ? { targetAmountInr: l.targetAmountInr.trim() } : {}),
  ...(l.expectedReturnPct.trim() ? { expectedReturnPct: l.expectedReturnPct.trim() } : {}),
  ...(l.lineType ? { lineType: l.lineType as PlanLineBody["lineType"] } : {}),
  status: l.status as PlanLineBody["status"],
  ...l.keep,
});

function PlanDialog({
  clientId, plan, onClose, onDone,
}: {
  clientId: string;
  plan?: PlanOut;
  onClose: () => void;
  onDone: () => Promise<void>;
}) {
  const editing = plan !== undefined;
  const products = useProductsListProducts();
  const [name, setName] = useState(plan?.planName ?? "");
  const [day, setDay] = useState(plan?.planDate ?? "");
  const [status, setStatus] = useState(plan?.status === "draft" ? "draft" : "active");
  const [notes, setNotes] = useState(plan?.notes ?? "");
  const [lines, setLines] = useState<LineState[]>(plan ? plan.lines.map(fromLine) : [blankLine()]);
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const patch = (i: number, change: Partial<LineState>) =>
    setLines((prev) => prev.map((l, n) => (n === i ? { ...l, ...change } : l)));

  async function submit(e: FormEvent) {
    e.preventDefault();
    const problem = !editing && !name.trim() ? "Give the plan a name."
      : !editing && !day ? "Choose the plan date."
      : lines.length === 0 ? "A plan needs at least one line."
      : lines.some((l) => !l.target) ? "Choose a target for every line."
      : lines.some((l) => !l.targetPct.trim() && !l.targetAmountInr.trim()) ? "Give every line a target % or a target amount."
      : editing && reason.trim().length < 3 ? "Give a reason of at least 3 characters."
      : null;
    setError(problem);
    if (problem) return;
    setBusy(true);
    try {
      const body = lines.map(toBody);
      if (editing) {
        await advisoryUpdateAllocationPlan(clientId, plan.id, {
          status: status as PlanUpdate["status"], notes: notes.trim() || null, lines: body, reason: reason.trim(),
        });
      } else {
        await advisoryCreateAllocationPlan(clientId, {
          planName: name.trim(), planDate: day, status: status as PlanCreate["status"],
          ...(notes.trim() ? { notes: notes.trim() } : {}), lines: body,
        });
      }
      await onDone();
    } catch (err) {
      setError(toApiError(err).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !busy ? onClose() : undefined)}>
      <DialogContent className="max-h-[90vh] gap-5 overflow-y-auto sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit plan ${plan.planName}` : "Add allocation plan"}</DialogTitle>
          <DialogDescription>
            {editing
              ? "Changing the lines saves a new version and keeps the old one. Notes and status change in place."
              : "A plan is one name on one date. Each line targets an asset class or a product. The newest active plan of a name replaces the earlier ones."}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            {editing ? null : (
              <>
                <FieldControl field={{ key: "plan-name", label: "Plan name", kind: "text", required: true }} value={name} onChange={setName} />
                <FieldControl field={{ key: "plan-date", label: "Plan date", kind: "date", required: true }} value={day} onChange={setDay} />
              </>
            )}
            <FieldControl field={{ key: "plan-status", label: "Status", kind: "select", required: true, options: PLAN_STATUS_OPTIONS }} value={status} onChange={setStatus} />
            <FieldControl field={{ key: "plan-notes", label: "Notes", kind: "area" }} value={notes} onChange={setNotes} />
          </div>

          <fieldset className="grid gap-2">
            <legend className="mb-1 text-sm font-medium">Lines</legend>
            {lines.map((l, i) => (
              <div key={i} role="group" aria-label={`Line ${i + 1}`} className="grid gap-2 rounded-lg border p-3 sm:grid-cols-6">
                <select aria-label={`Line ${i + 1} target`} value={l.target} onChange={(e) => patch(i, { target: e.target.value })} className={`${CONTROL} sm:col-span-2`}>
                  <option value="">Choose a target…</option>
                  <optgroup label="Asset class">
                    {Object.entries(ASSET_CLASS_LABEL).map(([k, v]) => <option key={k} value={`ac:${k}`}>{v}</option>)}
                  </optgroup>
                  <optgroup label="Product">
                    {(products.data?.data ?? []).map((p) => <option key={p.id} value={`pr:${p.id}`}>{p.name}</option>)}
                  </optgroup>
                </select>
                <input aria-label={`Line ${i + 1} target %`} placeholder="Target %" inputMode="decimal" value={l.targetPct} onChange={(e) => patch(i, { targetPct: e.target.value })} className={CONTROL} />
                <input aria-label={`Line ${i + 1} target amount`} placeholder="Amount ₹" inputMode="decimal" value={l.targetAmountInr} onChange={(e) => patch(i, { targetAmountInr: e.target.value })} className={CONTROL} />
                <input aria-label={`Line ${i + 1} expected return %`} placeholder="Return %" inputMode="decimal" value={l.expectedReturnPct} onChange={(e) => patch(i, { expectedReturnPct: e.target.value })} className={CONTROL} />
                <div className="flex gap-2">
                  <select aria-label={`Line ${i + 1} type`} value={l.lineType} onChange={(e) => patch(i, { lineType: e.target.value })} className={CONTROL}>
                    <option value="">Type</option>
                    {LINE_TYPE_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                  <select aria-label={`Line ${i + 1} status`} value={l.status} onChange={(e) => patch(i, { status: e.target.value })} className={CONTROL}>
                    {LINE_STATUS_OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                  <Button type="button" size="icon-sm" variant="ghost" aria-label={`Remove line ${i + 1}`} onClick={() => setLines((prev) => prev.filter((_, n) => n !== i))}>
                    <Trash2 className="size-4" />
                  </Button>
                </div>
              </div>
            ))}
            <Button type="button" size="sm" variant="outline" className="w-fit" onClick={() => setLines((prev) => [...prev, blankLine()])}>
              <Plus className="size-4" />
              Add line
            </Button>
          </fieldset>

          {editing ? (
            <FieldControl field={{ key: "plan-reason", label: "Reason for the change", kind: "text", required: true, wide: true }} value={reason} onChange={setReason} />
          ) : null}
          {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button type="submit" disabled={busy}>{editing ? "Save changes" : "Add plan"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The plan against today's holdings, asked for only when it is opened. */
function PlanAgainstActual({ clientId, planId }: { clientId: string; planId: string }) {
  const q = useBoardsPlanVsActual(clientId, planId, undefined, { query: { meta: { silent: true } } });
  if (q.isLoading) return <p className="text-sm text-muted-foreground" role="status">Loading…</p>;
  if (!q.data) return <p className="text-sm text-destructive" role="alert">The comparison could not be loaded.</p>;
  return <PlanActualTable plan={q.data.data} />;
}

function PlanCard({
  clientId, plan, canWrite, onEdit, onArchive,
}: {
  clientId: string;
  plan: PlanOut;
  canWrite: boolean;
  onEdit: () => void;
  onArchive: () => void;
}) {
  const old = plan.status === "superseded";
  const [actual, setActual] = useState(false);
  return (
    <article aria-label={`${plan.planName} version ${plan.versionNum}`} className={`grid gap-3 rounded-lg border p-4 ${old ? "bg-muted/30" : ""}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-sm font-semibold">{plan.planName}</h3>
          <span className="text-xs text-muted-foreground">{formatDate(plan.planDate)} · version {plan.versionNum}</span>
          <Badge variant="outline" className="font-normal">{word(PLAN_STATUS_LABEL, plan.status)}</Badge>
        </div>
        <div className="flex items-center gap-1">
          {old ? null : (
            <Button size="sm" variant="outline" aria-expanded={actual} onClick={() => setActual((v) => !v)}>
              {actual ? "Hide actual" : "Plan against actual"}
            </Button>
          )}
          <HistoryButton kind="plan" clientId={clientId} id={plan.id} name={`${plan.planName}, version ${plan.versionNum}`} />
          {canWrite && !old ? (
            <>
              <Button size="icon-sm" variant="ghost" aria-label={`Edit plan ${plan.planName}`} onClick={onEdit}><Pencil className="size-4" /></Button>
              <Button size="icon-sm" variant="ghost" aria-label={`Archive plan ${plan.planName}`} onClick={onArchive}><Trash2 className="size-4" /></Button>
            </>
          ) : null}
        </div>
      </div>
      {plan.notes ? <p className="text-sm text-muted-foreground">{plan.notes}</p> : null}
      <div className="overflow-x-auto rounded-md border">
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b bg-muted/60">
              {["Target", "Where", "Target %", "Target amount", "Expected return", "Type", "Status"].map((h) => (
                <th key={h} className={TH}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {plan.lines.map((l) => (
              <tr key={l.id} className="border-b last:border-0">
                <td className={TD}>{l.productName ?? (l.assetClass ? (ASSET_CLASS_LABEL[l.assetClass] ?? l.assetClass) : "—")}</td>
                <td className={TD}>{[l.holderCode, l.accountCode].filter(Boolean).join(" · ") || "—"}</td>
                <td className={`${TD} text-right tabular-nums`}>{l.targetPct ? percent(l.targetPct) : "—"}</td>
                <td className={`${TD} text-right tabular-nums`}>{l.targetAmountInr ? rupees(l.targetAmountInr) : "—"}</td>
                <td className={`${TD} text-right tabular-nums`}>{l.expectedReturnPct ? percent(l.expectedReturnPct) : "—"}</td>
                <td className={TD}>{word(LINE_TYPE_LABEL, l.lineType)}</td>
                <td className={TD}>{word(LINE_STATUS_LABEL, l.status)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {actual && !old ? <PlanAgainstActual clientId={clientId} planId={plan.id} /> : null}
    </article>
  );
}

export function PlansTab({ clientId, canWrite }: { clientId: string; canWrite: boolean }) {
  const qc = useQueryClient();
  const [history, setHistory] = useState(false);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<PlanOut | null>(null);
  const [archiving, setArchiving] = useState<PlanOut | null>(null);
  const q = useAdvisoryListAllocationPlans(
    clientId, history ? { includeSuperseded: true } : undefined, { query: { meta: { silent: true } } },
  );
  // The first key part is the address, so this refreshes the plain and the with-history lists.
  // A plan's comparison and history have addresses below that one.
  const plansPath = String(getAdvisoryListAllocationPlansQueryKey(clientId)[0]);
  const refresh = () =>
    qc.invalidateQueries({
      predicate: (query) => {
        const path = String(query.queryKey[0]);
        return path.startsWith(plansPath) || path === getBoardsActivePlansVsActualQueryKey(clientId)[0];
      },
    });
  const rows = q.data?.data ?? [];

  return (
    <section aria-label="Allocation plans" className="grid content-start gap-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">Allocation plans</h2>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-sm text-muted-foreground">
            <input type="checkbox" checked={history} onChange={(e) => setHistory(e.target.checked)} />
            Show earlier versions
          </label>
          {canWrite ? (
            <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
              <Plus className="size-4" />
              Add plan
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
          No allocation plans yet. Add the targets CREST proposes, by asset class or product.
        </p>
      ) : (
        <div className="grid gap-3">
          {rows.map((p) => (
            <PlanCard key={p.id} clientId={clientId} plan={p} canWrite={canWrite} onEdit={() => setEditing(p)} onArchive={() => setArchiving(p)} />
          ))}
        </div>
      )}
      {adding ? (
        <PlanDialog clientId={clientId} onClose={() => setAdding(false)} onDone={async () => { await refresh(); setAdding(false); }} />
      ) : null}
      {editing ? (
        <PlanDialog clientId={clientId} plan={editing} onClose={() => setEditing(null)} onDone={async () => { await refresh(); setEditing(null); }} />
      ) : null}
      {archiving ? (
        <ArchiveDialog
          title={`Archive plan ${archiving.planName}`}
          onClose={() => setArchiving(null)}
          onConfirm={async (reason) => {
            await advisoryArchiveAllocationPlan(clientId, archiving.id, { reason });
            await refresh();
            setArchiving(null);
          }}
        />
      ) : null}
    </section>
  );
}
