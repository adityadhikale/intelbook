"use client";

// Allocation plan against actual (PLAN.md M7). New money and Switch lines count what was added
// since the plan date; the others count what is held in all. A target % is of all advised
// holdings. The API works out every figure and state; this only shows them.
import type { PlanActualLineOut, PlanActualOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";
import { LINE_TYPE_LABEL, PLAN_STATE_LABEL, word } from "@/lib/advisory";
import { formatDate } from "@/lib/format";
import { ASSET_CLASS_LABEL, percent, rupees } from "@/lib/portfolio";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";
const NUM = `${TD} text-right tabular-nums whitespace-nowrap`;

export const targetName = (l: Pick<PlanActualLineOut, "productName" | "assetClass">) =>
  l.productName ?? (l.assetClass ? (ASSET_CLASS_LABEL[l.assetClass] ?? l.assetClass) : "—");

function notes(l: PlanActualLineOut): string[] {
  const out: string[] = [];
  if (l.costUnknown) out.push("Some holdings carry no cost, so what was added is not known.");
  if (l.sharedScope) out.push("Another line has the same target: the actual fills lines marked deployed first, then the earliest deploy-by date.");
  else if (l.overlaps) out.push("Overlaps another line, so some holdings count in both.");
  if (l.lateAccounts.length > 0) {
    out.push(
      `Counted as added, as first recorded after the plan date: ${l.lateAccounts
        .map((a) => `${a.accountCode} (${formatDate(a.firstDate)})`).join(", ")}.`,
    );
  }
  return out;
}

export function PlanActualTable({ plan }: { plan: PlanActualOut }) {
  return (
    <div className="grid gap-2">
      {plan.planDateAhead ? (
        <p className="text-sm text-amber-700">This plan is dated after {formatDate(plan.asOfDate)}, so nothing counts as added yet.</p>
      ) : null}
      <div className="overflow-x-auto rounded-md border" tabIndex={0}>
        <table className="w-full border-collapse" aria-label={`${plan.planName}: plan against actual`}>
          <thead>
            <tr className="border-b bg-muted/60">
              <th className={TH}>Target</th>
              <th className={TH}>Measured by</th>
              <th className={`${TH} text-right`}>Target</th>
              <th className={`${TH} text-right`}>Actual</th>
              <th className={`${TH} text-right`}>Still to go</th>
              <th className={TH}>State</th>
              <th className={TH}>Deploy by</th>
            </tr>
          </thead>
          <tbody>
            {plan.lines.map((l) => {
              const both = (amount: string | null, pct: string | null) =>
                [amount !== null ? rupees(amount) : null, pct !== null ? percent(pct, 1) : null].filter(Boolean).join(" · ") || "—";
              const gap = l.gapAmount !== null ? Number(l.gapAmount) : null;
              return (
                <tr key={l.lineId} className="border-b last:border-0">
                  <td className={TD}>
                    <span className="font-medium">{targetName(l)}</span>
                    <span className="block text-xs text-muted-foreground">
                      {[l.holderName, l.accountCode].filter(Boolean).join(" · ") || "All advised holdings"}
                    </span>
                    {notes(l).map((n) => <span key={n} className="block max-w-sm text-xs text-muted-foreground">{n}</span>)}
                  </td>
                  <td className={TD}>
                    {[
                      l.targetAmount !== null && l.basis === "added" ? `Added since ${formatDate(plan.planDate)}` : null,
                      l.targetAmount !== null && l.basis === "held" ? "Total held" : null,
                      l.targetPct !== null ? "Share of advised holdings" : null,
                    ].filter(Boolean).join(" · ")}
                    {l.lineType ? <span className="block text-xs text-muted-foreground">{word(LINE_TYPE_LABEL, l.lineType)}</span> : null}
                  </td>
                  <td className={NUM}>{both(l.targetAmount, l.targetPct)}</td>
                  <td className={NUM}>
                    {both(l.targetAmount !== null ? l.actualAmount : null, l.targetPct !== null ? l.actualPct : null)}
                  </td>
                  <td className={NUM}>{gap === null ? "—" : gap > 0 ? rupees(gap) : gap < 0 ? `${rupees(-gap)} over` : "None"}</td>
                  <td className={TD}><Badge variant="outline" className="font-normal">{word(PLAN_STATE_LABEL, l.state)}</Badge></td>
                  <td className={`${TD} whitespace-nowrap`}>
                    {l.deployByDate ? (
                      <span className={l.overdue ? "font-medium text-amber-700" : ""}>
                        {formatDate(l.deployByDate)}{l.overdue ? " (overdue)" : ""}
                      </span>
                    ) : (l.deploymentTimeline ?? "—")}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">
        As of {formatDate(plan.asOfDate)} · advised holdings {rupees(plan.advisedTotal)} · not covered by any line {rupees(plan.notCoveredValue)}
      </p>
    </div>
  );
}
