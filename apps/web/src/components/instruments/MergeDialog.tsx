"use client";

// Merge an instrument into another (PLAN.md M6): its aliases and names move to the one kept,
// and it is marked merged. Admin only; the merge is audited and cannot be undone from here.
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import {
  getInstrumentsGetInstrumentQueryKey,
  instrumentsMergeInstrument,
  useInstrumentsListInstruments,
} from "@/api/generated/intelbook";
import type { InstrumentDetailOut } from "@/api/generated/model";
import { FormError, FormField } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { label } from "@/lib/clients";
import { ASSET_CLASS_LABEL } from "@/lib/instruments";
import { refreshViewsAndConcentration } from "@/lib/refresh";
import { toApiError } from "@/services/api";

export function MergeDialog({
  open,
  onOpenChange,
  instrument,
  onMerged,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  instrument: InstrumentDetailOut;
  /** Called with the instrument that was kept. */
  onMerged: (kept: InstrumentDetailOut) => void;
}) {
  const queryClient = useQueryClient();
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  const [targetId, setTargetId] = useState<string | null>(null);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string | null>(null);

  useEffect(() => {
    if (open) {
      setSearch("");
      setTerm("");
      setTargetId(null);
      setReason("");
      setReasonError(null);
    }
  }, [open]);
  useEffect(() => {
    const t = setTimeout(() => setTerm(search.trim()), 300);
    return () => clearTimeout(t);
  }, [search]);

  const found = useInstrumentsListInstruments(
    { q: term, page_size: 10 },
    { query: { enabled: open && term.length >= 2 } },
  );
  const candidates = (found.data?.data ?? []).filter((c) => c.id !== instrument.id);

  const merge = useMutation({
    meta: { silent: true },
    mutationFn: () => instrumentsMergeInstrument(instrument.id, { targetId: targetId ?? "", reason: reason.trim() }),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/instruments"] });
      void queryClient.invalidateQueries({ queryKey: getInstrumentsGetInstrumentQueryKey(instrument.id) });
      void queryClient.invalidateQueries({ queryKey: getInstrumentsGetInstrumentQueryKey(r.data.id) });
      void refreshViewsAndConcentration(queryClient);
    },
  });

  const close = (next: boolean) => {
    if (!next && merge.isPending) return;
    if (!next) merge.reset();
    onOpenChange(next);
  };

  const submit = () => {
    if (reason.trim().length < 3) {
      setReasonError("Give a reason of at least 3 characters.");
      return;
    }
    setReasonError(null);
    merge.mutate(undefined, {
      onSuccess: (r) => {
        toast.success(r.message);
        onOpenChange(false);
        onMerged(r.data);
      },
    });
  };

  const apiError = merge.isError ? toApiError(merge.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Merge {instrument.name}</DialogTitle>
          <DialogDescription>
            Choose the instrument to keep. This one is marked merged, and its names and aliases move to the one you keep.
          </DialogDescription>
        </DialogHeader>
        <div className="grid gap-4">
          <FormError message={apiError?.message ?? null} />
          <FormField id="merge-search" label="Find the instrument to keep" autoComplete="off"
            placeholder="Name, ISIN, symbol or code" value={search} onChange={(e) => setSearch(e.target.value)} />
          {term.length >= 2 ? (
            <ul aria-label="Instruments to keep" className="grid max-h-56 gap-1 overflow-y-auto">
              {found.isLoading ? <li className="text-sm text-muted-foreground">Searching…</li> : null}
              {!found.isLoading && candidates.length === 0 ? (
                <li className="text-sm text-muted-foreground">No instrument matches.</li>
              ) : null}
              {candidates.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    aria-pressed={targetId === c.id}
                    onClick={() => setTargetId(c.id)}
                    className={`w-full rounded-md border px-3 py-2 text-left text-sm hover:bg-muted ${targetId === c.id ? "border-foreground bg-muted" : ""}`}
                  >
                    <span className="font-medium">{c.name}</span>
                    <span className="ml-2 text-xs text-muted-foreground">
                      {[c.isin, label(ASSET_CLASS_LABEL, c.assetClass)].filter(Boolean).join(" · ")}
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
          <FormField id="merge-reason" label="Reason" autoComplete="off" value={reason}
            onChange={(e) => setReason(e.target.value)} error={reasonError ?? undefined} />
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={merge.isPending}>
            Cancel
          </Button>
          <Button onClick={submit} disabled={merge.isPending || !targetId}>
            {merge.isPending ? "Merging…" : "Merge"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
