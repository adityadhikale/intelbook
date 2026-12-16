"use client";

// Holder page (PLAN.md §15 screen 7): the holder's details with the PAN masked. An Admin can
// reveal the full PAN; it shows for 30 seconds and every reveal is in the audit log (§22.4).
import { ArrowLeft, Eye, EyeOff, Pencil } from "lucide-react";
import Link from "next/link";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { useHoldersGetHolder, useHoldersRevealPan } from "@/api/generated/intelbook";
import { HolderDialog } from "@/components/holders/HolderDialog";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { formatDate, formatDateTime } from "@/lib/format";
import { HOLDER_TYPE_LABEL, TAX_STATUS_LABEL } from "@/lib/holders";
import { toApiError } from "@/services/api";

const SHOW_PAN_MS = 30_000;

function Detail({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function HolderOverview({ clientId, holderId }: { clientId: string; holderId: string }) {
  const { can } = usePermissions();
  const query = useHoldersGetHolder(holderId, { query: { meta: { silent: true } } });
  // gcTime 0 and reset() below: the full PAN is not kept in TanStack's mutation cache.
  const reveal = useHoldersRevealPan({ mutation: { meta: { silent: true }, gcTime: 0 } });
  const [pan, setPan] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);

  // The full PAN stays on screen briefly and never in the query cache.
  useEffect(() => {
    if (!pan) return;
    const timer = setTimeout(() => setPan(null), SHOW_PAN_MS);
    return () => clearTimeout(timer);
  }, [pan]);
  const masked = query.data?.data.panMasked;
  useEffect(() => setPan(null), [masked]); // a changed PAN hides the old one

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading holder…</p>;
  }
  const h = query.data?.data;
  // A holder of another client's URL is treated as not found.
  if (query.isError || !h || h.clientId !== clientId) {
    const status = query.isError ? toApiError(query.error).status : 404;
    const notFound = !query.isError || [404, 422].includes(status);
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">{notFound ? "Holder not found" : "Holder could not be loaded"}</h1>
        <p className="text-sm text-muted-foreground">{notFound ? "It may have been deleted." : "Try again in a moment."}</p>
        <Link href={`/clients/${clientId}`} className="text-sm underline">Back to the client</Link>
      </div>
    );
  }

  const showPan = () =>
    reveal.mutate(
      { holderId },
      {
        onSuccess: (r) => {
          setPan(r.data.pan);
          reveal.reset();
          toast.info(r.message);
        },
        onError: (error) => toast.error(toApiError(error).message),
      },
    );

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href={`/clients/${clientId}`} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {h.clientCode}
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-2xl font-semibold">{h.name}</h1>
            <span className="tabular-nums text-muted-foreground">{h.holderCode}</span>
            <span className="text-sm text-muted-foreground">{label(HOLDER_TYPE_LABEL, h.holderType)}</span>
          </div>
          {can("edit_in_portal") ? (
            <Button variant="outline" onClick={() => setEditing(true)}>
              <Pencil className="size-4" />
              Edit holder
            </Button>
          ) : null}
        </div>
      </div>

      <section aria-label="Holder details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="PAN">
            <span className="flex flex-wrap items-center gap-2">
              <span className="font-mono tabular-nums" aria-live="polite">{pan ?? h.panMasked ?? "—"}</span>
              {h.panMasked && can("reveal_pan") ? (
                pan ? (
                  <Button size="sm" variant="ghost" className="h-7 px-2" onClick={() => setPan(null)}>
                    <EyeOff className="size-4" />
                    Hide
                  </Button>
                ) : (
                  <Button size="sm" variant="ghost" className="h-7 px-2" onClick={showPan} disabled={reveal.isPending}>
                    <Eye className="size-4" />
                    Reveal
                  </Button>
                )
              ) : null}
            </span>
          </Detail>
          <Detail term="Relation">{h.relation ?? "—"}</Detail>
          <Detail term="Date of birth">{formatDate(h.dateOfBirth)}</Detail>
          <Detail term="Tax status">{label(TAX_STATUS_LABEL, h.taxStatus)}</Detail>
          <Detail term="KYC status">{h.kycStatus ?? "—"}</Detail>
          <Detail term="Created">{formatDateTime(h.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(h.updatedAt ?? h.createdAt)}</Detail>
          <div className="col-span-2 md:col-span-4">
            <Detail term="Notes">{h.notes ?? "—"}</Detail>
          </div>
        </dl>
      </section>

      <section className="grid gap-2" aria-label="Accounts">
        <h2 className="text-base font-semibold">Accounts</h2>
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No accounts yet.</p>
      </section>

      {can("edit_in_portal") ? (
        <HolderDialog open={editing} onOpenChange={setEditing} clientId={clientId} holder={h} />
      ) : null}
    </div>
  );
}
