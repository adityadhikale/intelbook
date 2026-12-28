"use client";

// Consolidated holdings (PLAN.md §15 screen 8): the same instrument across accounts and
// holders, the overlap list and concentration. Advised holdings only; the rest is memo.
import { ArrowLeft, ChevronDown, ChevronRight } from "lucide-react";
import Link from "next/link";
import { Fragment, useState } from "react";

import { useClientsGetClient, usePortfolioClientConsolidated } from "@/api/generated/intelbook";
import type { PositionOut } from "@/api/generated/model";
import { AsOfDate, useAsOfDate } from "@/components/portfolio/AsOfDate";
import { PricingNote } from "@/components/portfolio/PricingNote";
import { Badge } from "@/components/ui/badge";
import { formatDate, formatNumber } from "@/lib/format";
import { ASSET_CLASS_LABEL, costUnknown, percent, rupees, shareOf, signedRupees } from "@/lib/portfolio";
import { toApiError } from "@/services/api";
import { keepPreviousData } from "@tanstack/react-query";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const THR = `${TH} text-right`;
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";
const TDR = `${TD} text-right tabular-nums`;

const assetClass = (key: string) => ASSET_CLASS_LABEL[key] ?? key;

function Positions({ title, rows, total, empty }: { title: string; rows: PositionOut[]; total?: string; empty: string }) {
  // A share is of the gross advised holdings; cash, payables and negative rows have none.
  const hasShare = (p: PositionOut) => Number(p.value) > 0 && p.assetClass !== "cash" && p.assetClass !== "payable";
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (id: string) =>
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(id)) next.add(id);
      return next;
    });
  return (
    <section aria-label={title} className="grid content-start gap-2">
      <h2 className="text-base font-semibold">
        {title}
        {rows.length > 0 ? <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{rows.length}</span> : null}
      </h2>
      {rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">{empty}</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th className={TH}>Instrument</th>
                <th className={TH}>Class</th>
                <th className={THR}>Quantity</th>
                <th className={THR}>Value</th>
                {total ? <th className={THR}>Share of holdings</th> : null}
                <th className={THR}>P&amp;L</th>
                <th className={THR}>Accounts</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => {
                const isOpen = open.has(p.instrumentId);
                return (
                  <Fragment key={p.instrumentId}>
                    <tr className="border-b last:border-0">
                      <td className={TD}>
                        <button
                          type="button"
                          onClick={() => toggle(p.instrumentId)}
                          aria-expanded={isOpen}
                          aria-label={`${isOpen ? "Hide" : "Show"} accounts of ${p.name}`}
                          className="mr-1 inline-flex align-middle text-muted-foreground hover:text-foreground"
                        >
                          {isOpen ? <ChevronDown className="size-4" /> : <ChevronRight className="size-4" />}
                        </button>
                        <span className="font-medium">{p.name}</span>
                        {p.costDiffersForHolder ? (
                          <Badge variant="outline" className="ml-2 border-amber-500 font-normal text-amber-700">Cost differs</Badge>
                        ) : null}
                        {p.priceToCheck ? (
                          <Badge variant="outline" className="ml-2 border-amber-500 font-normal text-amber-700">Check for split or bonus</Badge>
                        ) : null}
                        {p.priceStale ? (
                          <Badge variant="outline" className="ml-2 border-amber-500 font-normal text-amber-700">Price of {formatDate(p.priceDate)}</Badge>
                        ) : null}
                      </td>
                      <td className={TD}>{assetClass(p.assetClass)}</td>
                      <td className={TDR}>{formatNumber(p.quantity, 4)}</td>
                      <td className={TDR}>{rupees(p.value)}</td>
                      {total ? <td className={TDR}>{hasShare(p) ? percent(shareOf(p.value, total), 1) : "—"}</td> : null}
                      <td className={TDR}>
                        {costUnknown(p.invested, p.linesWithoutCost) ? "—" : signedRupees(p.unrealisedPnl)}
                        {p.returnOnCostPct !== null && p.returnOnCostPct !== undefined ? (
                          <span className="ml-1 text-xs text-muted-foreground">({percent(p.returnOnCostPct)})</span>
                        ) : null}
                      </td>
                      <td className={TDR}>{p.accountCount}</td>
                    </tr>
                    {isOpen
                      ? p.accounts.map((a, i) => (
                          <tr key={`${p.instrumentId}-${i}`} className="border-b bg-muted/30 last:border-0">
                            <td className={`${TD} pl-10 text-muted-foreground`}>{a.accountCode}</td>
                            <td className={TD} />
                            <td className={TDR}>{formatNumber(a.quantity, 4)}</td>
                            <td className={TDR}>{rupees(a.value)}</td>
                            {total ? <td className={TD} /> : null}
                            <td className={`${TDR} text-muted-foreground`}>
                              {a.avgCost ? `Avg cost ${formatNumber(a.avgCost, 2)}` : "No cost"}
                            </td>
                            <td className={TD} />
                          </tr>
                        ))
                      : null}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function ConsolidatedView({ clientId }: { clientId: string }) {
  const [date] = useAsOfDate();
  const client = useClientsGetClient(clientId, { query: { meta: { silent: true } } });
  const query = usePortfolioClientConsolidated(clientId, date ? { date } : undefined, {
    query: { meta: { silent: true }, placeholderData: keepPreviousData },
  });
  const c = query.data?.data;
  const name = client.data?.data.name;

  const back = (
    <Link href={`/clients/${clientId}`} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
      <ArrowLeft className="size-4" />
      {name ?? "Client"}
    </Link>
  );

  const failure = query.isError ? toApiError(query.error) : null;
  const header = (
    <div className="grid gap-3">
      {back}
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="text-2xl font-semibold">Consolidated holdings</h1>
          {c ? (
            <p className="text-sm text-muted-foreground">
              {name ? `${name} · ` : ""}As of {formatDate(c.asOfDate)} · advised total {rupees(c.advisedTotal)}
            </p>
          ) : null}
        </div>
        <AsOfDate />
      </div>
    </div>
  );

  if (!c) {
    const notFound = failure?.status === 404;
    const badDate = failure?.status === 422;
    return (
      <div className="mx-auto grid w-full max-w-[1200px] gap-6">
        {header}
        {query.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading consolidated holdings…</p>
        ) : (
          <div className="grid max-w-md gap-1" role="alert">
            <h2 className="text-lg font-semibold">
              {notFound ? "Client not found" : badDate ? "That date is not valid" : "Holdings could not be loaded"}
            </h2>
            <p className="text-sm text-muted-foreground">
              {notFound ? "It may have been deleted." : badDate ? "Choose another date, or press Today." : "Try again in a moment."}
            </p>
          </div>
        )}
      </div>
    );
  }

  const conc = c.concentration;
  const nothing = c.positions.length === 0 && c.memo.length === 0;
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      {header}

      {nothing ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          No holdings on this date. Upload a template with holdings to see them here.
        </p>
      ) : (
        <>
          <PricingNote pricing={c.pricing} />
          <section aria-label="Concentration" className="grid gap-3">
            <h2 className="text-base font-semibold">Concentration</h2>
            <p className="text-xs text-muted-foreground">{conc.basis}</p>
            <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              <div className="grid gap-1 rounded-lg border p-4">
                <span className="text-xs text-muted-foreground">Top 10 holdings</span>
                <span className="text-xl font-semibold tabular-nums">{percent(conc.top10Pct, 1)}</span>
              </div>
              <div className="grid gap-1 rounded-lg border p-4">
                <span className="text-xs text-muted-foreground">Largest single stock</span>
                <span className="text-xl font-semibold tabular-nums">{percent(conc.largestStock?.weightPct, 1)}</span>
                <span className="truncate text-xs text-muted-foreground">{conc.largestStock?.name ?? "No stock held"}</span>
              </div>
              <div className="grid gap-1 rounded-lg border p-4">
                <span className="text-xs text-muted-foreground">Single fund house</span>
                <span className="text-xl font-semibold">
                  {conc.singleAmcPct ? percent(conc.singleAmcPct, 1) : "Not available yet"}
                </span>
                {conc.singleAmcPct ? null : (
                  <span className="text-xs text-muted-foreground">Instruments carry no fund house</span>
                )}
              </div>
              <div className="grid gap-1 rounded-lg border p-4">
                <span className="text-xs text-muted-foreground">Sectors</span>
                <span className="text-xl font-semibold tabular-nums">{conc.sectors.length}</span>
              </div>
            </div>
            {conc.sectors.length > 0 ? (
              <div className="overflow-x-auto rounded-lg border">
                <table className="w-full border-collapse">
                  <thead>
                    <tr className="border-b bg-muted/60">
                      <th className={TH}>Sector</th>
                      <th className={THR}>Value</th>
                      <th className={THR}>Share</th>
                    </tr>
                  </thead>
                  <tbody>
                    {conc.sectors.map((s) => (
                      <tr key={s.sector} className="border-b last:border-0">
                        <td className={TD}>{s.sector}</td>
                        <td className={TDR}>{rupees(s.value)}</td>
                        <td className={TDR}>{percent(s.weightPct, 1)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : null}
          </section>

          <Positions title="Advised holdings" rows={c.positions} total={conc.grossValue} empty="No advised holdings on this date." />
          <Positions
            title="Held in more than one account"
            rows={c.overlaps}
            empty="No instrument is held in more than one account."
          />
          {c.memo.length > 0 ? (
            <Positions title="Outside CREST advice (memo)" rows={c.memo} empty="" />
          ) : null}
        </>
      )}
    </div>
  );
}
