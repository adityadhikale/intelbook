"use client";

// Fee terms, newest first (PLAN.md M8): what applied when. A change adds a row and closes the
// one before it, so the history is never edited.
import { Badge } from "@/components/ui/badge";
import type { FeeScheduleOut } from "@/api/generated/model";
import { formatDate } from "@/lib/format";
import { CRYSTALLISATION_LABEL, FEE_PARTY_LABEL, formatPct } from "@/lib/products";
import { label } from "@/lib/clients";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function FeeTerms({
  rows,
  loading,
  error,
  empty,
  investmentName,
}: {
  rows: FeeScheduleOut[];
  loading: boolean;
  error: boolean;
  empty: string;
  /** Names the investment a row belongs to, on an account's page. */
  investmentName?: (scopeId: string) => string;
}) {
  if (loading) return <p className="text-sm text-muted-foreground" role="status">Loading fee terms…</p>;
  if (error) return <p className="text-sm text-destructive" role="alert">Fee terms could not be loaded.</p>;
  if (rows.length === 0) {
    return <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">{empty}</p>;
  }
  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b bg-muted/60">
            {investmentName ? <th scope="col" className={TH}>Investment</th> : null}
            <th scope="col" className={TH}>Fee party</th>
            <th scope="col" className={TH}>Operation</th>
            <th scope="col" className={TH}>Management</th>
            <th scope="col" className={TH}>Performance</th>
            <th scope="col" className={TH}>Hurdle</th>
            <th scope="col" className={TH}>Terms</th>
            <th scope="col" className={TH}>Effective from</th>
            <th scope="col" className={TH}>Effective to</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            const terms = [
              r.highWaterMark ? "High-water mark" : null,
              r.catchUp ? "Catch-up" : null,
              r.crystallisation ? label(CRYSTALLISATION_LABEL, r.crystallisation) : null,
            ].filter(Boolean);
            return (
              <tr key={r.id} className="border-b last:border-0">
                {investmentName ? <td className={TD}>{investmentName(r.scopeId)}</td> : null}
                <td className={TD}>
                  {label(FEE_PARTY_LABEL, r.feeParty)}
                  {r.approved ? null : (
                    <Badge variant="outline" className="ml-2 font-normal">Pending approval</Badge>
                  )}
                </td>
                <td className={`${TD} tabular-nums`}>{formatPct(r.operationFeePct)}</td>
                <td className={`${TD} tabular-nums`}>{formatPct(r.managementFeePct)}</td>
                <td className={`${TD} tabular-nums`}>{formatPct(r.performanceFeePct)}</td>
                <td className={`${TD} tabular-nums`}>{formatPct(r.hurdlePct)}</td>
                <td className={`${TD} text-muted-foreground`}>{terms.length ? terms.join(", ") : "—"}</td>
                <td className={`${TD} tabular-nums`}>{formatDate(r.effectiveFrom)}</td>
                <td className={TD}>
                  {r.isCurrent ? (
                    <Badge variant="default" className="font-normal">Current</Badge>
                  ) : (
                    <span className="tabular-nums">{formatDate(r.effectiveTo)}</span>
                  )}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
