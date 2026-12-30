// One entity's return for each period, before and after CREST's fee, against the benchmark.
import type { ReturnOut } from "@/api/generated/model";
import { cautions, datesOf, excess, periodLabel, returnText, toneOf } from "@/lib/performance";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const THR = `${TH} text-right`;
const TD = "px-3 py-1.5 text-sm whitespace-nowrap";
const TDR = `${TD} text-right tabular-nums`;

export function ReturnsTable({ returns, label, fees = true }: {
  returns: ReturnOut[];
  label: string;
  /** False where no return after fees applies. */
  fees?: boolean;
}) {
  return (
    <section aria-label={label} className="grid content-start gap-2">
      <h2 className="text-base font-semibold">{label}</h2>
      <div className="overflow-x-auto rounded-lg border" tabIndex={0}>
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b bg-muted/60">
              <th className={TH}>Period</th>
              <th className={THR}>Before CREST fee</th>
              {fees ? <th className={THR}>After CREST fee</th> : null}
              <th className={THR}>XIRR (estimated)</th>
              <th className={THR}>Benchmark</th>
              <th className={THR}>Ahead by</th>
            </tr>
          </thead>
          <tbody>
            {returns.map((r) => {
              // Against the benchmark: the return after fees where there is one.
              const ahead = excess(fees && r.net !== null ? r.net : r.value, r.benchmark);
              const notes = cautions(r);
              return (
                <tr key={r.period} className="border-b last:border-0">
                  <td className={TD}>
                    <span className="font-medium" title={datesOf(r)}>{periodLabel(r.period)}</span>
                    {notes.length > 0 ? (
                      <span className="block text-xs text-amber-700">{notes.join(" · ")}</span>
                    ) : null}
                  </td>
                  <td className={`${TDR} ${toneOf(r.value)}`}>{returnText(r.value)}</td>
                  {fees ? <td className={`${TDR} ${toneOf(r.net)}`}>{returnText(r.net)}</td> : null}
                  <td className={`${TDR} ${toneOf(r.xirr)}`}>{returnText(r.xirr)}</td>
                  <td className={TDR}>{returnText(r.benchmark)}</td>
                  <td className={`${TDR} ${toneOf(ahead)}`}>
                    {returnText(ahead).replace("%", " pts")}
                    {fees && r.net === null && ahead !== null ? (
                      <span className="block text-xs text-muted-foreground">before fee</span>
                    ) : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="text-xs text-muted-foreground">
        PMS and fund values are already after the manager&apos;s fees. XIRR is before CREST fee.
        {fees && returns.some((r) => r.value !== null && r.net === null)
          ? " A dash after CREST fee means no fee is entered for the whole period, or it cannot be worked out."
          : ""}
      </p>
    </section>
  );
}
