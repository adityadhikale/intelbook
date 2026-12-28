"use client";

// Key figures, breakdowns and account values on the Client Overview (PLAN.md §15 screen 5).
// Values are at market prices where there are any. Every figure is for the client's advised
// holdings, with the rest shown apart as memo. Each account shows the date of its latest snapshot.
import Link from "next/link";

import { usePortfolioClientValuation } from "@/api/generated/intelbook";
import type { AccountValuationOut, BreakdownRowOut, TotalsOut } from "@/api/generated/model";
import { AsOfDate, useAsOfDate } from "@/components/portfolio/AsOfDate";
import { PricingNote } from "@/components/portfolio/PricingNote";
import { Badge } from "@/components/ui/badge";
import { ACCOUNT_TYPE_LABEL } from "@/lib/accounts";
import { label as labelOf } from "@/lib/clients";
import { formatDate } from "@/lib/format";
import { ASSET_CLASS_LABEL, percent, rupees, shareOf, signedRupees } from "@/lib/portfolio";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const THR = `${TH} text-right`;
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";
const TDR = `${TD} text-right tabular-nums`;

function Kpi({ name, value, note, tone }: { name: string; value: string; note: string; tone?: string }) {
  return (
    <div className="grid gap-1 rounded-lg border p-4">
      <span className="text-xs text-muted-foreground">{name}</span>
      <span className={`text-xl font-semibold tabular-nums ${tone ?? ""}`}>{value}</span>
      <span className="text-xs text-muted-foreground">{note}</span>
    </div>
  );
}

const toneOf = (value: string | undefined) =>
  Number(value) < 0 ? "text-destructive" : "";

function Breakdown({ title, rows, labels }: { title: string; rows: BreakdownRowOut[]; labels?: Record<string, string> }) {
  // A share is of the positive rows; a payable or negative row has no share of its own.
  const total = rows.reduce((sum, r) => sum + Math.max(0, Number(r.advised.value)), 0);
  const hasMemo = rows.some((r) => r.memo.lines > 0);
  return (
    <section aria-label={title} className="grid content-start gap-2">
      <h3 className="text-sm font-semibold">{title}</h3>
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b bg-muted/60">
              <th className={TH}>{title.replace("By ", "")}</th>
              <th className={THR}>Advised</th>
              <th className={THR}>Share</th>
              {hasMemo ? <th className={THR}>Memo</th> : null}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.key ?? "none"} className="border-b last:border-0">
                <td className={TD}>{(r.key && labels?.[r.key]) || r.label}</td>
                <td className={TDR}>{rupees(r.advised.value)}</td>
                <td className={TDR}>{Number(r.advised.value) > 0 ? percent(shareOf(r.advised.value, total), 1) : "—"}</td>
                {hasMemo ? <td className={`${TDR} text-muted-foreground`}>{r.memo.lines > 0 ? rupees(r.memo.value) : "—"}</td> : null}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function AccountValues({ clientId, accounts }: { clientId: string; accounts: AccountValuationOut[] }) {
  return (
    <section aria-label="Account values" className="grid content-start gap-2">
      <h2 className="text-base font-semibold">Account values</h2>
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full border-collapse">
          <thead>
            <tr className="border-b bg-muted/60">
              <th className={TH}>Account</th>
              <th className={TH}>Holder</th>
              <th className={TH}>Type</th>
              <th className={TH}>Sleeve</th>
              <th className={TH}>Holdings as of</th>
              <th className={THR}>Advised</th>
              <th className={THR}>Memo</th>
            </tr>
          </thead>
          <tbody>
            {accounts.map((a) => (
              <tr key={a.accountId} className="border-b last:border-0">
                <td className={TD}>
                  <Link href={`/clients/${clientId}/accounts/${a.accountId}`} className="font-medium underline-offset-2 hover:underline">
                    {a.accountCode}
                  </Link>
                  {!a.isAdvised ? <Badge variant="outline" className="ml-2 font-normal">Not advised</Badge> : null}
                </td>
                <td className={TD}>{a.holderName}</td>
                <td className={TD}>{labelOf(ACCOUNT_TYPE_LABEL, a.accountType)}</td>
                <td className={TD}>{a.sleeve ?? "—"}</td>
                <td className={TD}>
                  {a.hasData ? (
                    <>
                      {formatDate(a.asOfDate)}
                      {a.stale ? (
                        <Badge variant="outline" className="ml-2 border-amber-500 font-normal text-amber-700">
                          Stale · {a.ageDays} {a.ageDays === 1 ? "day" : "days"}
                        </Badge>
                      ) : null}
                    </>
                  ) : (
                    <span className="text-muted-foreground">No data</span>
                  )}
                </td>
                <td className={TDR}>{a.hasData ? rupees(a.advised.value) : "—"}</td>
                <td className={`${TDR} text-muted-foreground`}>{a.hasData && a.memo.lines > 0 ? rupees(a.memo.value) : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

export function PortfolioPanel({ clientId }: { clientId: string }) {
  const [date] = useAsOfDate();
  const query = usePortfolioClientValuation(clientId, date ? { date } : undefined, {
    query: { meta: { silent: true } },
  });
  const v = query.data?.data;
  const advised: TotalsOut | undefined = v?.advised;
  const empty = v ? v.advised.lines === 0 && v.memo.lines === 0 : false;
  const asOf = v ? `As of ${formatDate(v.asOfDate)}` : "";
  // With no invested amount on any advised line, P&L and return are unknown, not zero.
  const costed = advised ? advised.lines - advised.linesWithoutCost > 0 : false;
  const note = query.isError ? "Could not be loaded" : empty ? "No holdings yet" : asOf;

  return (
    <div className="grid gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-base font-semibold">Portfolio</h2>
        <AsOfDate />
      </div>
      <section aria-label="Key figures" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Kpi name="Advised net worth" value={v && !empty ? rupees(advised?.value) : "—"} note={note} />
        <Kpi name="Invested" value={v && !empty ? rupees(advised?.invested) : "—"} note={note} />
        <Kpi name="P&L" value={v && !empty && costed ? signedRupees(advised?.unrealisedPnl) : "—"} note={note} tone={toneOf(advised?.unrealisedPnl)} />
        <Kpi name="Return on cost" value={v && !empty && costed ? percent(advised?.returnOnCostPct) : "—"} note={note} tone={toneOf(advised?.returnOnCostPct ?? undefined)} />
      </section>
      {query.isError ? (
        <p className="text-sm text-destructive" role="alert">The portfolio figures could not be loaded.</p>
      ) : null}
      {v && !empty ? <PricingNote pricing={v.pricing} /> : null}
      {v && v.memo.lines > 0 ? (
        <p className="text-sm text-muted-foreground">
          Outside CREST advice (memo): {rupees(v.memo.value)}. It is not in the figures above.
        </p>
      ) : null}
      {advised && advised.linesWithoutCost > 0 ? (
        <p className="text-sm text-muted-foreground">
          {advised.linesWithoutCost} advised {advised.linesWithoutCost === 1 ? "line has" : "lines have"} no
          invested amount, so P&amp;L and return on cost leave {advised.linesWithoutCost === 1 ? "it" : "them"} out.
        </p>
      ) : null}
      {v && !empty ? (
        <div className="grid gap-6 lg:grid-cols-3">
          <Breakdown title="By sleeve" rows={v.bySleeve} />
          <Breakdown title="By holder" rows={v.byHolder} />
          <Breakdown title="By asset class" rows={v.byAssetClass} labels={ASSET_CLASS_LABEL} />
        </div>
      ) : null}
      {v && v.accountsWithoutData.length > 0 && !empty ? (
        <p className="text-sm text-muted-foreground">
          No holdings loaded on this date for: {v.accountsWithoutData.join(", ")}.
        </p>
      ) : null}
      {v && v.accounts.length > 0 && !empty ? <AccountValues clientId={clientId} accounts={v.accounts} /> : null}
    </div>
  );
}
