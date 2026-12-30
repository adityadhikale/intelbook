// Parts of the concentration figures, for one client and for all of them (PLAN.md M4, M7).
import type { BreachOut, WeightOut } from "@/api/generated/model";
import { BREACH_LABEL, word } from "@/lib/advisory";
import { percent, rupees } from "@/lib/portfolio";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

/** Shares above a limit an Admin has set. Nothing while no limit is passed. */
export function Breaches({ rows }: { rows: BreachOut[] }) {
  if (rows.length === 0) return null;
  return (
    <ul aria-label="Above a limit" className="grid gap-1 rounded-lg border border-amber-500 p-3 text-sm">
      {rows.map((b) => (
        <li key={`${b.kind}-${b.name}`}>
          <span className="font-medium">{word(BREACH_LABEL, b.kind)}: {b.name}</span>{" "}
          <span className="tabular-nums">{percent(b.weightPct)} is above the limit of {percent(b.limitPct)}</span>
        </li>
      ))}
    </ul>
  );
}

export function WithoutHouse({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    <p className="text-xs text-muted-foreground">
      {count} {count === 1 ? "fund has" : "funds have"} no fund house recorded, so the fund house shares are not complete. An Admin
      adds it on the instrument.
    </p>
  );
}

export function Weights({ head, rows }: { head: string; rows: WeightOut[] }) {
  if (rows.length === 0) return null;
  return (
    <div className="max-h-96 overflow-auto rounded-lg border" tabIndex={0}>
      <table className="w-full border-collapse" aria-label={`Share by ${head.toLowerCase()}`}>
        <thead>
          <tr className="border-b bg-muted/60">
            <th className={TH}>{head}</th>
            <th className={`${TH} text-right`}>Value</th>
            <th className={`${TH} text-right`}>Share</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.name} className="border-b last:border-0">
              <td className={TD}>{r.name}</td>
              <td className={`${TD} text-right tabular-nums`}>{rupees(r.value)}</td>
              <td className={`${TD} text-right tabular-nums`}>{percent(r.weightPct, 1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
