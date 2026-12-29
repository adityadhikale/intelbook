"use client";

// A product's assets, returns, value over time and investors (PLAN.md §15 screen 13).
import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import {
  usePerformanceListBenchmarks,
  usePerformanceProductPerformance,
  useProductsUpdateProduct,
} from "@/api/generated/intelbook";
import type { ProductInvestorOut } from "@/api/generated/model";
import { ReturnsTable } from "@/components/performance/ReturnsTable";
import { Toggle } from "@/components/performance/Toggle";
import { ValueChart } from "@/components/performance/ValueChart";
import { formatDate, formatNumber } from "@/lib/format";
import { BASES, periodLabel, returnText, toneOf, valueOn, type Basis } from "@/lib/performance";
import { rupees } from "@/lib/portfolio";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const THR = `${TH} text-right`;
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";
const TDR = `${TD} text-right tabular-nums`;
const COLUMNS = ["1M", "FYTD", "1Y", "SI"];

const money = (value: string | null) => (value === null ? "—" : rupees(value));
const pct = (value: string | null) => (value === null ? "—" : `${formatNumber(Number(value), 2)}%`);

function Investors({ rows, basis }: { rows: ProductInvestorOut[]; basis: Basis }) {
  if (rows.length === 0) {
    return (
      <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
        No account is in this product yet.
      </p>
    );
  }
  return (
    <div className="overflow-x-auto rounded-lg border" tabIndex={0}>
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b bg-muted/60">
            <th className={TH}>Client</th>
            <th className={THR}>Value</th>
            <th className={THR}>Committed</th>
            <th className={THR}>Subscribed</th>
            <th className={THR}>CREST fee</th>
            {COLUMNS.map((c) => <th key={c} className={THR}>{periodLabel(c)}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.clientId} className="border-b last:border-0">
              <td className={TD}>
                <Link href={`/clients/${row.clientId}`} className="font-medium underline-offset-2 hover:underline">
                  {row.clientName}
                </Link>
                <span className="ml-2 text-xs text-muted-foreground">
                  {row.accounts} {row.accounts === 1 ? "account" : "accounts"}
                </span>
              </td>
              <td className={TDR}>{rupees(row.value)}</td>
              <td className={TDR}>{money(row.committed)}</td>
              <td className={TDR}>{money(row.subscribed)}</td>
              <td className={TDR}>{pct(row.crestFeePct)}</td>
              {COLUMNS.map((c) => {
                const value = valueOn(row.returns.find((r) => r.period === c), basis);
                return <td key={c} className={`${TDR} ${toneOf(value)}`}>{returnText(value)}</td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function ProductPerformance({ productId, canEdit }: { productId: string; canEdit: boolean }) {
  const [basis, setBasis] = useState<Basis>("before");
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const benchmarks = usePerformanceListBenchmarks({ query: { meta: { silent: true }, enabled: canEdit } });
  const update = useProductsUpdateProduct({ mutation: { meta: { silent: true } } });
  const query = usePerformanceProductPerformance(productId, undefined, {
    query: {
      meta: { silent: true },
      placeholderData: keepPreviousData,
      refetchInterval: (q) => (q.state.data?.data.updating ? 5000 : false),
    },
  });
  const p = query.data?.data;

  if (!p) {
    return (
      <p className="text-sm text-muted-foreground" role="status">
        {query.isError ? "Assets and returns could not be loaded." : "Loading assets and returns…"}
      </p>
    );
  }

  const choose = async (benchmarkId: string) => {
    setError(null);
    try {
      await update.mutateAsync({ productId, data: { benchmarkId } });
      await queryClient.invalidateQueries();
    } catch (e) {
      setError(toApiError(e).message);
    }
  };

  return (
    <div className="grid gap-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid gap-1">
          <h2 className="text-base font-semibold">
            Assets {rupees(p.aum)} <span className="font-normal text-muted-foreground">in {p.accountCount} {p.accountCount === 1 ? "account" : "accounts"}</span>
          </h2>
          <p className="text-sm text-muted-foreground">
            As of {formatDate(p.asOfDate)} · against {p.benchmarkName ?? "no benchmark"}
            {p.benchmarkLoaded ? "" : " (no values loaded)"}
          </p>
        </div>
        {canEdit && benchmarks.data ? (
          <label className="flex items-center gap-2 text-xs text-muted-foreground">
            Benchmark
            <select className="h-8 rounded-md border bg-background px-2 text-sm text-foreground" value={p.benchmarkId ?? ""}
              disabled={update.isPending} onChange={(e) => choose(e.target.value)}>
              {benchmarks.data.data.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
            </select>
          </label>
        ) : null}
      </div>
      {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
      {p.updating ? <p className="text-sm text-amber-700" role="status">Figures are being worked out again. This page refreshes by itself.</p> : null}
      <div className="grid gap-6 lg:grid-cols-2">
        <ReturnsTable label="Returns" returns={p.returns} />
        <ValueChart points={p.history} />
      </div>
      <section aria-label="Investors" className="grid gap-2">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-base font-semibold">Investors</h2>
          <Toggle name="Fees" options={BASES} value={basis} onChange={setBasis} />
        </div>
        <Investors rows={p.investors} basis={basis} />
      </section>
    </div>
  );
}
