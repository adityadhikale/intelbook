"use client";

// Client performance (PLAN.md §15 screen 10): returns before and after CREST's fee against the
// benchmark, for the client, holders, sleeves and accounts, and the value over time.
import { keepPreviousData, useQueryClient } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { Fragment, useState } from "react";

import {
  useClientsGetClient,
  useClientsUpdateClient,
  usePerformanceClientPerformance,
  usePerformanceListBenchmarks,
} from "@/api/generated/intelbook";
import type { ReturnRowOut } from "@/api/generated/model";
import { FeeDialog } from "@/components/performance/FeeDialog";
import { ReturnsTable } from "@/components/performance/ReturnsTable";
import { Toggle } from "@/components/performance/Toggle";
import { ValueChart } from "@/components/performance/ValueChart";
import { AsOfDate, useAsOfDate } from "@/components/portfolio/AsOfDate";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { formatDate } from "@/lib/format";
import { BASES, periodLabel, returnText, toneOf, valueOn, type Basis } from "@/lib/performance";
import { ASSET_CLASS_LABEL } from "@/lib/portfolio";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const THR = `${TH} text-right`;
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";
const TDR = `${TD} text-right tabular-nums`;

const LEVELS = [
  { key: "account", label: "Accounts" },
  { key: "holder", label: "Holders" },
  { key: "sleeve", label: "Sleeves" },
  { key: "holding", label: "Holdings" },
  { key: "asset_class", label: "Asset classes" },
] as const;
const COLUMNS = ["1M", "3M", "6M", "FYTD", "1Y", "SI"];

function Breakdown({ rows, clientId, level, basis }: {
  rows: ReturnRowOut[];
  clientId: string;
  level: string;
  basis: Basis;
}) {
  return (
    <div className="overflow-x-auto rounded-lg border" tabIndex={0}>
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b bg-muted/60">
            <th className={TH}>Name</th>
            {COLUMNS.map((c) => <th key={c} className={THR}>{periodLabel(c)}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <Fragment key={row.key ?? "none"}>
            <tr className="border-b last:border-0">
              <td className={TD}>
                {level === "account" && row.key ? (
                  <Link href={`/clients/${clientId}/accounts/${row.key}`} className="font-medium underline-offset-2 hover:underline">
                    {row.label}
                  </Link>
                ) : level === "asset_class" ? (
                  ASSET_CLASS_LABEL[row.label] ?? row.label
                ) : (
                  row.label
                )}
                {row.isAdvised ? null : <span className="ml-2 text-xs text-muted-foreground">memo</span>}
              </td>
              {COLUMNS.map((c) => {
                const value = valueOn(row.returns.find((r) => r.period === c), basis);
                return <td key={c} className={`${TDR} ${toneOf(value)}`}>{returnText(value)}</td>;
              })}
            </tr>
            {row.nativeReturns ? (
              <tr className="border-b text-muted-foreground last:border-0">
                <td className={`${TD} pl-6`}>In {row.currency}</td>
                {COLUMNS.map((c) => {
                  const value = row.nativeReturns?.find((r) => r.period === c)?.value;
                  return <td key={c} className={`${TDR} ${toneOf(value)}`}>{returnText(value)}</td>;
                })}
              </tr>
            ) : null}
            </Fragment>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const names = (codes: string[]) => (codes.length > 6 ? `${codes.slice(0, 6).join(", ")} and ${codes.length - 6} more` : codes.join(", "));

export function PerformanceView({ clientId }: { clientId: string }) {
  const [date] = useAsOfDate();
  const [basis, setBasis] = useState<Basis>("before");
  const [level, setLevel] = useState<(typeof LEVELS)[number]["key"]>("account");
  const [feeOpen, setFeeOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const { can } = usePermissions();
  const canEdit = can("edit_in_portal");
  const client = useClientsGetClient(clientId, { query: { meta: { silent: true } } });
  const benchmarks = usePerformanceListBenchmarks({ query: { meta: { silent: true }, enabled: canEdit } });
  const update = useClientsUpdateClient({ mutation: { meta: { silent: true } } });
  const query = usePerformanceClientPerformance(clientId, date ? { date } : undefined, {
    query: {
      meta: { silent: true },
      placeholderData: keepPreviousData,
      // While the worker is working the daily values out, ask again.
      refetchInterval: (q) => (q.state.data?.data.updating ? 5000 : false),
    },
  });
  const p = query.data?.data;
  // Holdings and asset classes are worked out only when asked for.
  const lines = level === "holding" || level === "asset_class" ? level : null;
  const byLine = usePerformanceClientPerformance(
    clientId,
    { ...(date ? { date } : {}), level: lines },
    { query: { meta: { silent: true }, enabled: lines !== null } },
  );
  const name = client.data?.data.name;

  const choose = async (benchmarkId: string) => {
    setError(null);
    try {
      await update.mutateAsync({ clientId, data: { defaultBenchmarkId: benchmarkId } });
      await queryClient.invalidateQueries();
    } catch (e) {
      setError(toApiError(e).message);
    }
  };

  const header = (
    <div className="grid gap-3">
      <Link href={`/clients/${clientId}`} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
        <ArrowLeft className="size-4" />
        {name ?? "Client"}
      </Link>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="text-2xl font-semibold">Performance</h1>
          {p ? (
            <p className="text-sm text-muted-foreground">
              {name ? `${name} · ` : ""}As of {formatDate(p.asOfDate)} · against {p.benchmarkName ?? "no benchmark"}
            </p>
          ) : null}
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {canEdit && p && benchmarks.data ? (
            <label className="flex items-center gap-2 text-xs text-muted-foreground">
              Benchmark
              <select className="h-8 rounded-md border bg-background px-2 text-sm text-foreground" value={p.benchmarkId ?? ""}
                disabled={update.isPending} onChange={(e) => choose(e.target.value)}>
                {benchmarks.data.data.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
              </select>
            </label>
          ) : null}
          {canEdit ? <Button size="sm" variant="outline" onClick={() => setFeeOpen(true)}>CREST fee</Button> : null}
          <AsOfDate />
        </div>
      </div>
    </div>
  );

  if (!p) {
    return (
      <div className="mx-auto grid w-full max-w-[1200px] gap-6">
        {header}
        {query.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading returns…</p>
        ) : (
          <p className="text-sm text-destructive" role="alert">
            {toApiError(query.error).status === 404 ? "Client not found." : "Returns could not be loaded."}
          </p>
        )}
      </div>
    );
  }

  const whole = p.rows.find((r) => r.level === "client");
  const rows = (lines ? byLine.data?.data.rows ?? [] : p.rows).filter((r) => r.level === level);
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      {header}
      {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
      {p.periods.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          No holdings on this date, so there are no returns yet.
        </p>
      ) : (
        <>
          <div className="grid gap-1 text-sm text-muted-foreground">
            {p.updating ? <p className="text-amber-700" role="status">Figures are being worked out again. This page refreshes by itself.</p> : null}
            <p>
              Returns are for the advised holdings. After CREST fee also takes off CREST&apos;s fee.
            </p>
            {p.accountsWithoutFeeTerms.length > 0 ? (
              <p>No return after fees for the client: no CREST fee is entered for {names(p.accountsWithoutFeeTerms)}.</p>
            ) : null}
            {p.accountsWaitingForHoldings.length > 0 ? (
              <p>
                Money moved after the latest holdings of {names(p.accountsWaitingForHoldings)}, so the days since are
                left out until newer holdings are loaded.
              </p>
            ) : null}
            {p.accountsWithEstimatedFlows.length > 0 ? (
              <p>Money in and out is estimated from the invested amount for {names(p.accountsWithEstimatedFlows)}.</p>
            ) : null}
            {p.benchmarkLoaded ? null : <p>No values are loaded for the benchmark, so it shows a dash.</p>}
          </div>
          <div className="grid gap-6 lg:grid-cols-2">
            {whole ? <ReturnsTable label="Whole client" returns={whole.returns} /> : null}
            <ValueChart points={p.history} />
          </div>
          <section aria-label="Breakdown" className="grid gap-2">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <Toggle name="Level" options={LEVELS} value={level} onChange={setLevel} />
              {lines ? null : <Toggle name="Fees" options={BASES} value={basis} onChange={setBasis} />}
            </div>
            {lines ? (
              <p className="text-sm text-muted-foreground">
                Before CREST&apos;s fee, without dividends and interest. Money put in or taken out is estimated from the
                invested amount. Cash is left out.
              </p>
            ) : null}
            {lines && !byLine.data ? (
              <p className="text-sm text-muted-foreground" role="status">
                {byLine.isError ? "These returns could not be loaded." : "Working these out…"}
              </p>
            ) : (
              <Breakdown rows={rows} clientId={clientId} level={level} basis={lines ? "before" : basis} />
            )}
          </section>
        </>
      )}
      {feeOpen ? (
        <FeeDialog clientId={clientId} onClose={() => setFeeOpen(false)}
          onSaved={() => queryClient.invalidateQueries()} />
      ) : null}
    </div>
  );
}
