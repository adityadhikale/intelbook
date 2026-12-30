"use client";

// CREST's view on an instrument and which clients hold it (PLAN.md M6, M7), today.
import Link from "next/link";

import { useFirmViewsListFirmViews, usePortfolioInstrumentHolders } from "@/api/generated/intelbook";
import { Badge } from "@/components/ui/badge";
import { PRIORITY_LABEL, VIEW_LABEL, word } from "@/lib/advisory";
import { formatDate, formatNumber } from "@/lib/format";
import { rupees } from "@/lib/portfolio";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function InstrumentHolders({ instrumentId }: { instrumentId: string }) {
  const views = useFirmViewsListFirmViews({ instrumentId }, { query: { meta: { silent: true } } });
  const q = usePortfolioInstrumentHolders(instrumentId, { query: { meta: { silent: true } } });
  const view = views.data?.data[0];
  const h = q.data?.data;
  return (
    <>
      <section aria-label="Firm view" className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border p-4 text-sm">
        <h2 className="text-base font-semibold">Firm view</h2>
        {view ? (
          <>
            <Badge variant="outline" className="font-normal">{word(VIEW_LABEL, view.view)}</Badge>
            {view.conviction ? <span>{word(PRIORITY_LABEL, view.conviction)} conviction</span> : null}
            {view.targetPrice ? <span className="tabular-nums">Target {view.currency} {formatNumber(view.targetPrice, 2)}</span> : null}
            <span className="text-muted-foreground">since {formatDate(view.effectiveFrom)}</span>
            {view.isExpired ? <span className="font-medium text-amber-700">Expired on {formatDate(view.expiresOn)}</span> : null}
          </>
        ) : (
          <span className="text-muted-foreground">
            {views.isLoading ? "Loading…" : views.isError ? "It could not be loaded." : "None yet."}
          </span>
        )}
        <Link href="/advisory" className="ml-auto underline underline-offset-2">All firm views</Link>
      </section>

      <section aria-label="Who holds it" className="grid gap-2">
        <h2 className="text-base font-semibold">
          Who holds it
          {h && h.holders.length > 0 ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">
              {h.clients} {h.clients === 1 ? "client" : "clients"} · {formatNumber(h.quantity, 4)} units · {rupees(h.value)}
            </span>
          ) : null}
        </h2>
        {q.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading…</p>
        ) : !h ? (
          <p className="text-sm text-destructive" role="alert">The holders could not be loaded.</p>
        ) : h.holders.length === 0 ? (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No client holds it today.</p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full border-collapse" aria-label="Who holds it">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th className={TH}>Client</th>
                  <th className={TH}>Holder</th>
                  <th className={TH}>Account</th>
                  <th className={`${TH} text-right`}>Quantity</th>
                  <th className={`${TH} text-right`}>Value</th>
                  <th className={TH}>Holdings of</th>
                </tr>
              </thead>
              <tbody>
                {h.holders.map((r, i) => (
                  <tr key={`${r.accountId}-${i}`} className="border-b last:border-0">
                    <td className={TD}>
                      <Link href={`/clients/${r.clientId}`} className="font-medium underline-offset-2 hover:underline">{r.clientName}</Link>
                      <span className="ml-2 text-xs text-muted-foreground">{r.clientCode}</span>
                    </td>
                    <td className={TD}>{r.holderName}</td>
                    <td className={TD}>
                      {r.accountCode}
                      {r.advised ? null : <Badge variant="outline" className="ml-2 font-normal">Outside advice</Badge>}
                    </td>
                    <td className={`${TD} text-right tabular-nums`}>{formatNumber(r.quantity, 4)}</td>
                    <td className={`${TD} text-right tabular-nums`}>{rupees(r.value)}</td>
                    <td className={TD}>{r.holdingsDate ? formatDate(r.holdingsDate) : "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
