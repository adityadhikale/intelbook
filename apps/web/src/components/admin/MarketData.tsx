"use client";

// Admin → Market data (PLAN.md M11, M12): the last load of each source, held instruments without
// a recent price, and the history. Analysts may look; an Admin can load a day again.
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import {
  getAdminMarketDataListRunsQueryKey,
  useAdminMarketDataListRuns,
  useAdminMarketDataRunAgain,
} from "@/api/generated/intelbook";
import type { MarketDataRunInSource, MarketDataRunOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { usePermissions } from "@/hooks/usePermissions";
import { formatDate, formatDateTime, formatNumber } from "@/lib/format";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 align-top text-sm";
const REFRESH_MS = 30_000;

export const SOURCES: Record<string, string> = {
  nse: "NSE prices",
  bse: "BSE prices",
  amfi: "Mutual fund NAVs (AMFI)",
  fbil: "Exchange rates (FBIL)",
  benchmarks: "Benchmarks",
  holidays: "Market holidays",
};

function Status({ status }: { status: string | null }) {
  if (status === null) return <span className="text-muted-foreground">Never loaded</span>;
  if (status === "ok") return <Badge variant="secondary">Loaded</Badge>;
  return status === "failed" ? <Badge variant="destructive">Failed</Badge> : <Badge variant="outline">Running</Badge>;
}

function RunAgain() {
  const queryClient = useQueryClient();
  const [source, setSource] = useState<MarketDataRunInSource>("nse");
  const [date, setDate] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const run = useAdminMarketDataRunAgain({ mutation: { meta: { silent: true } } }); // shown here

  async function submit(event: FormEvent) {
    event.preventDefault();
    setProblem(null);
    try {
      const done = await run.mutateAsync({ data: { source, date } });
      toast.success(done.message);
      void queryClient.invalidateQueries({ queryKey: getAdminMarketDataListRunsQueryKey() });
    } catch (error) {
      setProblem(toApiError(error).message);
    }
  }

  return (
    <form onSubmit={(e) => void submit(e)} className="grid gap-2 rounded-lg border p-4">
      <h2 className="text-sm font-semibold">Load a day again</h2>
      <div className="flex flex-wrap items-end gap-3">
        <div className="grid gap-1">
          <Label htmlFor="md-source">Source</Label>
          <select
            id="md-source"
            className="h-9 rounded-md border border-input bg-transparent px-3 text-sm"
            value={source}
            onChange={(e) => setSource(e.target.value as MarketDataRunInSource)}
          >
            {(["nse", "bse", "amfi"] as const).map((s) => (<option key={s} value={s}>{SOURCES[s]}</option>))}
          </select>
        </div>
        <div className="grid gap-1">
          <Label htmlFor="md-date">Date</Label>
          <Input id="md-date" type="date" required value={date} onChange={(e) => setDate(e.target.value)} />
        </div>
        <Button type="submit" disabled={run.isPending || date === ""}>Load</Button>
      </div>
      {problem ? <p role="alert" className="text-sm text-destructive">{problem}</p> : null}
    </form>
  );
}

function Runs({ runs }: { runs: MarketDataRunOut[] }) {
  if (runs.length === 0) return <p className="text-sm text-muted-foreground">Nothing has been loaded yet.</p>;
  return (
    <div className="overflow-x-auto rounded-lg border">
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b bg-muted/60">
            <th scope="col" className={TH}>Started</th>
            <th scope="col" className={TH}>Source</th>
            <th scope="col" className={TH}>For</th>
            <th scope="col" className={TH}>Result</th>
            <th scope="col" className={`${TH} text-right`}>Rows</th>
            <th scope="col" className={TH}>Started by</th>
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr key={r.id} className="border-b last:border-0">
              <td className={`${TD} whitespace-nowrap tabular-nums`}>{formatDateTime(r.startedAt)}</td>
              <td className={TD}>{SOURCES[r.source] ?? r.source}</td>
              <td className={`${TD} whitespace-nowrap tabular-nums`}>{r.forDate ? formatDate(r.forDate) : "—"}</td>
              <td className={TD}>
                <Status status={r.status} />
                {r.error ? <span className="block text-destructive">{r.error}</span> : null}
              </td>
              <td className={`${TD} text-right tabular-nums`}>
                {r.rowsLoaded === null ? "—" : formatNumber(r.rowsLoaded, 0)}
              </td>
              <td className={TD}>{r.startedByName ?? "IntelBook"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function MarketData() {
  const { can } = usePermissions();
  const query = useAdminMarketDataListRuns({ query: { meta: { silent: true }, refetchInterval: REFRESH_MS } });
  const data = query.data?.data;

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold">Market data</h1>
        <p className="text-sm text-muted-foreground">Prices, fund NAVs, exchange rates and benchmark values.</p>
      </div>

      {data ? (
        <>
          {query.isError ? (
            <p className="text-sm text-destructive" role="alert">The latest status could not be loaded. This may be out of date.</p>
          ) : null}
          {data.downloadsOn ? (
            can("rerun_market_data") ? <RunAgain /> : null
          ) : (
            <p className="rounded-lg border bg-muted/40 p-4 text-sm">
              Automatic downloads are switched off. Files are loaded on the server until CREST has confirmed the
              publishers&apos; terms.
            </p>
          )}

          <section className="grid gap-2" aria-labelledby="md-sources">
            <h2 id="md-sources" className="text-lg font-semibold">Sources</h2>
            <div className="overflow-x-auto rounded-lg border">
              <table className="w-full border-collapse">
                <thead>
                  <tr className="border-b bg-muted/60">
                    <th scope="col" className={TH}>Source</th>
                    <th scope="col" className={TH}>Last result</th>
                    <th scope="col" className={TH}>Last tried</th>
                    <th scope="col" className={TH}>Last loaded</th>
                    <th scope="col" className={TH}>For</th>
                  </tr>
                </thead>
                <tbody>
                  {data.sources.map((s) => (
                    <tr key={s.source} className="border-b last:border-0">
                      <td className={`${TD} font-medium`}>{SOURCES[s.source] ?? s.source}</td>
                      <td className={TD}><Status status={s.lastStatus} /></td>
                      <td className={`${TD} whitespace-nowrap tabular-nums`}>{s.lastRunAt ? formatDateTime(s.lastRunAt) : "—"}</td>
                      <td className={`${TD} whitespace-nowrap tabular-nums`}>{s.lastOkAt ? formatDateTime(s.lastOkAt) : "—"}</td>
                      <td className={`${TD} whitespace-nowrap tabular-nums`}>{s.lastOkDate ? formatDate(s.lastOkDate) : "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="grid gap-2" aria-labelledby="md-stale">
            <h2 id="md-stale" className="text-lg font-semibold">Held instruments without a recent price ({data.stale.length})</h2>
            {data.stale.length === 0 ? (
              <p className="text-sm text-muted-foreground">Every held instrument with a published price has a recent one.</p>
            ) : (
              <div className="max-h-96 overflow-auto rounded-lg border">
                <table className="w-full border-collapse">
                  <thead>
                    <tr className="border-b bg-muted/60">
                      <th scope="col" className={TH}>Instrument</th>
                      <th scope="col" className={TH}>ISIN</th>
                      <th scope="col" className={TH}>Last price</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.stale.map((s) => (
                      <tr key={s.instrumentId} className="border-b last:border-0">
                        <td className={TD}>{s.name}</td>
                        <td className={`${TD} tabular-nums`}>{s.isin ?? "—"}</td>
                        <td className={`${TD} whitespace-nowrap tabular-nums`}>{s.lastPriceDate ? formatDate(s.lastPriceDate) : "None"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="grid gap-2" aria-labelledby="md-runs">
            <h2 id="md-runs" className="text-lg font-semibold">History</h2>
            <Runs runs={data.runs} />
          </section>
        </>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">The market-data status could not be loaded.</p>
      ) : (
        <p className="text-sm text-muted-foreground" role="status">Loading market data…</p>
      )}
    </div>
  );
}
