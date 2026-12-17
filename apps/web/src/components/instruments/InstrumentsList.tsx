"use client";

// Instruments (PLAN.md §15 screen 9): the master list of securities, searchable by name, ISIN,
// symbol or code, with the data steward's queue one filter away (Status: Unverified). Every
// role reads; an Admin adds.
import { Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";

import { useInstrumentsListInstruments } from "@/api/generated/intelbook";
import type {
  InstrumentsListInstrumentsAssetClass,
  InstrumentsListInstrumentsStatus,
} from "@/api/generated/model";
import { InstrumentDialog } from "@/components/instruments/InstrumentDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { ASSET_CLASS_LABEL, INSTRUMENT_STATUS_LABEL } from "@/lib/instruments";

const PAGE_SIZE = 50;
const ALL = "all";
const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

function useDebounced(value: string, ms = 300) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return debounced;
}

export function InstrumentsList() {
  const { can } = usePermissions();
  const router = useRouter();
  const [search, setSearch] = useState("");
  const [assetClass, setAssetClass] = useState(ALL);
  const [status, setStatus] = useState(ALL);
  const [page, setPage] = useState(1);
  const [adding, setAdding] = useState(false);
  const q = useDebounced(search.trim());

  const query = useInstrumentsListInstruments({
    q: q || undefined,
    asset_class: assetClass === ALL ? undefined : (assetClass as InstrumentsListInstrumentsAssetClass),
    status: status === ALL ? undefined : (status as InstrumentsListInstrumentsStatus),
    page,
    page_size: PAGE_SIZE,
  });
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtered = Boolean(q) || assetClass !== ALL || status !== ALL;

  // A new search or filter starts from the first page.
  const change = <T,>(set: (v: T) => void) => (v: T) => {
    set(v);
    setPage(1);
  };
  useEffect(() => {
    if (query.isSuccess && page > pages) setPage(pages);
  }, [query.isSuccess, page, pages]);

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Instruments</h1>
        {can("manage_users") ? (
          <Button onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add instrument
          </Button>
        ) : null}
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <div className="relative w-full max-w-sm">
          <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input
            aria-label="Search instruments"
            placeholder="Name, ISIN, symbol or code"
            className="pl-9"
            value={search}
            onChange={(e) => change(setSearch)(e.target.value)}
          />
        </div>
        <Select value={assetClass} onValueChange={change(setAssetClass)}>
          <SelectTrigger aria-label="Asset class" className="w-44"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>All asset classes</SelectItem>
            {Object.entries(ASSET_CLASS_LABEL).map(([k, v]) => (<SelectItem key={k} value={k}>{v}</SelectItem>))}
          </SelectContent>
        </Select>
        <Select value={status} onValueChange={change(setStatus)}>
          <SelectTrigger aria-label="Status" className="w-40"><SelectValue /></SelectTrigger>
          <SelectContent>
            <SelectItem value={ALL}>Any status</SelectItem>
            {Object.entries(INSTRUMENT_STATUS_LABEL).map(([k, v]) => (<SelectItem key={k} value={k}>{v}</SelectItem>))}
          </SelectContent>
        </Select>
        {query.isSuccess ? (
          <span className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString("en-IN")} {total === 1 ? "instrument" : "instruments"}
            {filtered ? " found" : ""}
          </span>
        ) : null}
      </div>

      {query.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading instruments…</p>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">Instruments could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {filtered
            ? "No instrument matches. Try fewer words, or check the filters."
            : "No instruments yet. The NSE, BSE and AMFI lists are loaded from their files, or an Admin adds one."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Name</th>
                <th scope="col" className={TH}>ISIN</th>
                <th scope="col" className={TH}>Asset class</th>
                <th scope="col" className={TH}>Symbol / code</th>
                <th scope="col" className={TH}>Currency</th>
                <th scope="col" className={TH}>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((i) => (
                <tr key={i.id} className="border-b last:border-0">
                  <td className={`${TD} max-w-[28rem] truncate font-medium`}>
                    <Link href={`/instruments/${i.id}`} className="hover:underline">{i.name}</Link>
                  </td>
                  <td className={`${TD} font-mono text-xs tabular-nums`}>{i.isin ?? "—"}</td>
                  <td className={TD}>{label(ASSET_CLASS_LABEL, i.assetClass)}</td>
                  <td className={`${TD} text-muted-foreground`}>
                    {i.nseSymbol ?? i.bseCode ?? i.amfiCode ?? i.ticker ?? "—"}
                  </td>
                  <td className={`${TD} text-muted-foreground`}>{i.currency}</td>
                  <td className={TD}>
                    <Badge variant={i.status === "active" ? "default" : "outline"} className="font-normal">
                      {label(INSTRUMENT_STATUS_LABEL, i.status)}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {pages > 1 ? (
        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-muted-foreground tabular-nums">
            Page {page} of {pages}
          </span>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
              Previous
            </Button>
            <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>
              Next
            </Button>
          </div>
        </div>
      ) : null}

      {can("manage_users") ? (
        <InstrumentDialog open={adding} onOpenChange={setAdding} onSaved={(i) => router.push(`/instruments/${i.id}`)} />
      ) : null}
    </div>
  );
}
