"use client";

// Holders on the Client Overview (PLAN.md §15 screen 5): code, name, type, relation, masked
// PAN and tax status, each opening the holder's page. Analyst and Admin add holders here.
import { Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useHoldersListHolders } from "@/api/generated/intelbook";
import { HolderDialog } from "@/components/holders/HolderDialog";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { HOLDER_TYPE_LABEL, TAX_STATUS_LABEL } from "@/lib/holders";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 text-sm whitespace-nowrap";

export function HoldersSection({ clientId }: { clientId: string }) {
  const { can } = usePermissions();
  const [adding, setAdding] = useState(false);
  const holders = useHoldersListHolders(clientId);
  const rows = holders.data?.data ?? [];

  return (
    <section aria-label="Holders" className="grid content-start gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          Holders
          {rows.length > 0 ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{rows.length}</span>
          ) : null}
        </h2>
        {can("create_client") ? (
          <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add holder
          </Button>
        ) : null}
      </div>
      {holders.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading holders…</p>
      ) : holders.isError ? (
        <p className="text-sm text-destructive" role="alert">Holders could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          No holders yet. Add the legal owners (people, HUFs, companies) whose accounts CREST tracks.
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Holder Code</th>
                <th scope="col" className={TH}>Name</th>
                <th scope="col" className={TH}>Type</th>
                <th scope="col" className={TH}>Relation</th>
                <th scope="col" className={TH}>PAN</th>
                <th scope="col" className={TH}>Tax status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.id} className="border-b last:border-0">
                  <td className={`${TD} font-medium tabular-nums`}>{h.holderCode}</td>
                  <td className={TD}>
                    <Link href={`/clients/${clientId}/holders/${h.id}`} className="hover:underline">
                      {h.name}
                    </Link>
                  </td>
                  <td className={TD}>{label(HOLDER_TYPE_LABEL, h.holderType)}</td>
                  <td className={`${TD} text-muted-foreground`}>{h.relation ?? "—"}</td>
                  <td className={`${TD} font-mono text-xs tabular-nums`}>{h.panMasked ?? "—"}</td>
                  <td className={`${TD} text-muted-foreground`}>{label(TAX_STATUS_LABEL, h.taxStatus)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {can("create_client") ? (
        <HolderDialog open={adding} onOpenChange={setAdding} clientId={clientId} />
      ) : null}
    </section>
  );
}
