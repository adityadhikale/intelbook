"use client";

// CREST's fee for the whole client (PLAN.md M8). A fee entered on an investment comes first.
import { useState, type FormEvent } from "react";

import { useProductsAddClientFees, useProductsListClientFees } from "@/api/generated/intelbook";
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
import { formatPct } from "@/lib/products";
import { toApiError } from "@/services/api";

const FIELDS = [
  { name: "managementFeePct", label: "Management fee % a year" },
  { name: "performanceFeePct", label: "Performance fee %" },
  { name: "hurdlePct", label: "Hurdle % a year" },
] as const;

export function FeeDialog({ clientId, onClose, onSaved }: {
  clientId: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const current = useProductsListClientFees(clientId, { query: { meta: { silent: true } } });
  const add = useProductsAddClientFees({ mutation: { meta: { silent: true } } });
  const [values, setValues] = useState<Record<string, string>>({});
  const [from, setFrom] = useState("");
  const [highWaterMark, setHighWaterMark] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const terms = current.data?.data ?? [];

  const save = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    const given = Object.fromEntries(FIELDS.map((f) => [f.name, values[f.name]?.trim() || null]));
    if (Object.values(given).every((v) => v === null)) return setError("Enter at least one fee percentage.");
    if (!from) return setError("Enter the date the terms start.");
    try {
      await add.mutateAsync({
        clientId,
        data: { feeParty: "crest", effectiveFrom: from, highWaterMark, ...given },
      });
      onSaved();
      onClose();
    } catch (e) {
      setError(toApiError(e).message);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>CREST fee for this client</DialogTitle>
          <DialogDescription>
            Used for returns after fees on every account that has no CREST fee of its own on an investment. New terms
            replace the current ones from their start date.
          </DialogDescription>
        </DialogHeader>
        {terms.length > 0 ? (
          <ul className="grid gap-1 text-sm text-muted-foreground" aria-label="Fee terms so far">
            {terms.map((t) => (
              <li key={t.id}>
                From {formatDate(t.effectiveFrom)}
                {t.effectiveTo ? ` to ${formatDate(t.effectiveTo)}` : ""}: management {formatPct(t.managementFeePct)},
                performance {formatPct(t.performanceFeePct)}
              </li>
            ))}
          </ul>
        ) : null}
        <form onSubmit={save} className="grid gap-3">
          {FIELDS.map((f) => (
            <div key={f.name} className="grid gap-1">
              <Label htmlFor={f.name}>{f.label}</Label>
              <Input id={f.name} type="number" min="0" max="100" step="0.0001" value={values[f.name] ?? ""}
                onChange={(e) => setValues({ ...values, [f.name]: e.target.value })} />
            </div>
          ))}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" className="size-4 accent-primary" checked={highWaterMark}
              onChange={(e) => setHighWaterMark(e.target.checked)} />
            High-water mark
          </label>
          <div className="grid gap-1">
            <Label htmlFor="effectiveFrom">Effective from</Label>
            <Input id="effectiveFrom" type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
          </div>
          {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={add.isPending}>Save terms</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
