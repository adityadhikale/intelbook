// How the values on a page were found (PLAN.md §12.1): market prices, or as entered.
import type { PricingOut } from "@/api/generated/model";
import { formatDate, formatNumber } from "@/lib/format";

const holdings = (n: number) => (n === 1 ? "1 holding" : `${formatNumber(n, 0)} holdings`);

export function PricingNote({ pricing: p }: { pricing: PricingOut }) {
  if (p.lines === 0) return null;
  return (
    <div className="grid gap-1 text-sm text-muted-foreground">
      <p>
        {p.pricedLines === 0
          ? `Values are as entered${p.linesToCheck > 0 ? "" : ": no holding has a market price for this date"}.`
          : `${formatNumber(p.pricedLines, 0)} of ${holdings(p.lines)} (advised and memo) at market prices, the newest from ${formatDate(p.latestPriceDate)}. The others are as entered.`}
      </p>
      {p.staleLines > 0 ? <p className="text-amber-700">{holdings(p.staleLines)} valued at an old price.</p> : null}
      {p.linesToCheck > 0 ? (
        <p className="text-amber-700">
          {holdings(p.linesToCheck)} kept at the entered value: the price fell sharply. Check for a split or bonus
          issue, and upload holdings dated after the fall.
        </p>
      ) : null}
    </div>
  );
}
