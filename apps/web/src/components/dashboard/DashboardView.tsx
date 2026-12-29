"use client";

// Firm Home (PLAN.md §15 screen 3): advised assets, where they are, returns, what moved and
// what needs attention.
import Link from "next/link";
import { useState } from "react";

import { usePerformanceFirmDashboard } from "@/api/generated/intelbook";
import type { DashboardOut, MoverOut } from "@/api/generated/model";
import { ReturnsTable } from "@/components/performance/ReturnsTable";
import { ValueChart } from "@/components/performance/ValueChart";
import { formatDate, formatDateTime } from "@/lib/format";
import { returnText, toneOf } from "@/lib/performance";
import { ASSET_CLASS_LABEL, rupees, shareOf, signedRupees } from "@/lib/portfolio";

const TD = "px-3 py-1.5 text-sm";
const TDR = `${TD} text-right tabular-nums whitespace-nowrap`;
const SHOWN = 8;

const percentOf = (part: string, whole: string) => {
  const share = shareOf(part, whole);
  return share === null ? "—" : `${share.toFixed(1)}%`;
};

function Tile({ term, value, note }: { term: string; value: string; note?: string }) {
  return (
    <div className="grid content-start gap-1 rounded-lg border p-4">
      <p className="text-xs text-muted-foreground">{term}</p>
      <p className="text-xl font-semibold tabular-nums">{value}</p>
      {note ? <p className="text-xs text-muted-foreground">{note}</p> : null}
    </div>
  );
}

function Panel({ title, empty, children }: { title: string; empty?: string | null; children?: React.ReactNode }) {
  return (
    <section aria-label={title} className="grid content-start gap-2">
      <h2 className="text-base font-semibold">{title}</h2>
      {empty ? (
        <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">{empty}</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border" tabIndex={0}>{children}</div>
      )}
    </section>
  );
}

function Movers({ title, rows }: { title: string; rows: MoverOut[] }) {
  return (
    <Panel title={title} empty={rows.length === 0 ? "No price moves to show." : null}>
      <table className="w-full border-collapse">
        <tbody>
          {rows.map((row) => (
            <tr key={row.instrumentId} className="border-b last:border-0">
              <td className={TD}>
                <Link href={`/instruments/${row.instrumentId}`} className="underline-offset-2 hover:underline">{row.name}</Link>
              </td>
              <td className={`${TDR} ${toneOf(row.changePct)}`}>{returnText(row.changePct)}</td>
              <td className={`${TDR} ${toneOf(row.effect)}`}>{signedRupees(row.effect)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

function Attention({ d }: { d: DashboardOut }) {
  const counts: { text: string; href: string }[] = [];
  if (d.uploadsAwaitingReview) counts.push({ text: `Uploads awaiting review: ${d.uploadsAwaitingReview}`, href: "/uploads" });
  if (d.unverifiedInstruments) counts.push({ text: `Instruments to verify: ${d.unverifiedInstruments}`, href: "/instruments" });
  return (
    <div className="grid gap-6 lg:grid-cols-2">
      <div className="grid content-start gap-2">
        <Panel
          title="Holdings out of date"
          empty={d.staleCount === 0 ? "Every open account has recent holdings." : null}
        >
          <table className="w-full border-collapse">
            <tbody>
              {d.staleAccounts.slice(0, SHOWN).map((a) => (
                <tr key={a.accountId} className="border-b last:border-0">
                  <td className={TD}>
                    <Link href={`/clients/${a.clientId}/accounts/${a.accountId}`} className="underline-offset-2 hover:underline">
                      {a.clientName} · {a.accountCode}
                    </Link>
                  </td>
                  <td className={TDR}>{formatDate(a.asOfDate)}</td>
                  <td className={TDR}>{a.ageDays} days</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        {d.staleCount > SHOWN ? <p className="text-xs text-muted-foreground">{d.staleCount} accounts in all.</p> : null}
      </div>
      <Panel title="Actions due" empty={d.actionsDue.length === 0 ? "Nothing due in the next two weeks." : null}>
        <table className="w-full border-collapse">
          <tbody>
            {d.actionsDue.slice(0, SHOWN).map((a) => (
              <tr key={a.id} className="border-b last:border-0">
                <td className={TD}>
                  <Link href={`/clients/${a.clientId}/advisory`} className="underline-offset-2 hover:underline">{a.title}</Link>
                  <span className="ml-2 text-xs text-muted-foreground">{a.clientName}</span>
                </td>
                <td className={`${TDR} ${a.overdue ? "text-destructive" : ""}`}>
                  {a.overdue ? "Overdue " : ""}{formatDate(a.dueDate)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
      {counts.length > 0 ? (
        <ul className="flex flex-wrap gap-4 text-sm lg:col-span-2">
          {counts.map((c) => (
            <li key={c.href}><Link href={c.href} className="underline underline-offset-2">{c.text}</Link></li>
          ))}
        </ul>
      ) : null}
    </div>
  );
}

export function DashboardView() {
  const [allProducts, setAllProducts] = useState(false);
  const query = usePerformanceFirmDashboard({ query: { meta: { silent: true } } });
  const d = query.data?.data;
  const heading = <h1 className="text-2xl font-semibold">Firm Home</h1>;

  if (!d) {
    return (
      <div className="mx-auto grid w-full max-w-[1200px] gap-4">
        {heading}
        {query.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading the firm&apos;s figures…</p>
        ) : (
          <p className="text-sm text-destructive" role="alert">The figures could not be loaded.</p>
        )}
      </div>
    );
  }

  const products = allProducts ? d.byProduct : d.byProduct.slice(0, SHOWN);
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-1">
        {heading}
        <p className="text-sm text-muted-foreground">As of {formatDate(d.asOfDate)} · against {d.benchmarkName}</p>
      </div>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Tile term="Advised assets" value={rupees(d.advisedAum)} />
        <Tile
          term="Invested"
          value={d.advisedInvested === null ? "—" : rupees(d.advisedInvested)}
          note={d.advisedInvested === null ? "Some holdings have no cost" : undefined}
        />
        <Tile term="Active clients" value={String(d.activeClients)} />
        <Tile term="Holdings out of date" value={String(d.staleCount)} note="accounts" />
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <div className="grid content-start gap-2">
          {d.returns.length > 0 ? (
            <ReturnsTable label="Firm returns" returns={d.returns} />
          ) : (
            <Panel title="Firm returns" empty="Not worked out yet. They appear after the next update." />
          )}
          {d.returnsAsOf ? (
            <p className="text-xs text-muted-foreground">
              Worked out {d.returnsComputedAt ? formatDateTime(d.returnsComputedAt) : formatDate(d.returnsAsOf)}.
            </p>
          ) : null}
          {d.accountsWithoutFeeTerms > 0 ? (
            <p className="text-xs text-muted-foreground">
              No return after fees: {d.accountsWithoutFeeTerms} advised accounts have no CREST fee entered.
            </p>
          ) : null}
          {d.accountsWaitingForHoldings.length > 0 ? (
            <p className="text-xs text-muted-foreground">
              Money moved after the latest holdings of{" "}
              {d.accountsWaitingForHoldings.slice(0, 4).map((a) => `${a.clientName} · ${a.accountCode}`).join(", ")}
              {d.accountsWaitingForHoldings.length > 4 ? " and others" : ""}, so those days are left out.
            </p>
          ) : null}
        </div>
        <ValueChart points={d.history} title="Advised assets over time" />
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Panel title="Assets by class" empty={d.byAssetClass.length === 0 ? "No advised holdings yet." : null}>
          <table className="w-full border-collapse">
            <tbody>
              {d.byAssetClass.map((row) => (
                <tr key={row.key} className="border-b last:border-0">
                  <td className={TD}>{ASSET_CLASS_LABEL[row.key] ?? row.key}</td>
                  <td className={TDR}>{rupees(row.value)}</td>
                  <td className={TDR}>{percentOf(row.value, d.advisedAum)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <div className="grid content-start gap-2">
          <Panel title="Assets by product" empty={d.byProduct.length === 0 ? "No account is in a product yet." : null}>
            <table className="w-full border-collapse">
              <tbody>
                {products.map((row) => (
                  <tr key={row.productId} className="border-b last:border-0">
                    <td className={TD}>
                      <Link href={`/products/${row.productId}`} className="underline-offset-2 hover:underline">{row.name}</Link>
                    </td>
                    <td className={TDR}>{row.clients} {row.clients === 1 ? "client" : "clients"}</td>
                    <td className={TDR}>{rupees(row.value)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Panel>
          {d.byProduct.length > SHOWN ? (
            <button type="button" className="w-fit text-xs underline" onClick={() => setAllProducts(!allProducts)}>
              {allProducts ? "Show fewer" : `Show all ${d.byProduct.length}`}
            </button>
          ) : null}
        </div>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <Movers title="Moved assets up, last month" rows={d.topMovers.up} />
        <Movers title="Moved assets down, last month" rows={d.topMovers.down} />
      </div>
      <Attention d={d} />
    </div>
  );
}
