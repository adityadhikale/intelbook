"use client";

// Clients list (PLAN.md §15 screen 4, v1.6 M2), laid out after the owner's reference: a dense
// table under a filter bar, numbered pages. Every role reads; Analyst and Admin create.
// Advised AUM, Return FYTD and data health need holdings and prices, which come later; they
// show "—" and "No data" until then.
import { Plus, Search, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { useClientsListClients } from "@/api/generated/intelbook";
import type { ClientsListClientsParams } from "@/api/generated/model";
import { BusinessLineBadges, DataHealth } from "@/components/clients/ClientBadges";
import { NewClientDialog } from "@/components/clients/NewClientDialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { usePermissions } from "@/hooks/usePermissions";
import { BUSINESS_LINE_LABEL, CLIENT_STATUS_LABEL } from "@/lib/clients";
import { formatDate } from "@/lib/format";
import { cn } from "@/lib/utils";

const PAGE_SIZE = 25;
const ALL = "all";

function useDebounced(value: string, ms = 300) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

function Filter({
  id,
  label,
  value,
  onChange,
  options,
  disabled,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: Record<string, string>;
  disabled?: boolean;
}) {
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="text-xs font-medium text-muted-foreground">
        {label}
      </label>
      <Select value={value} onValueChange={onChange} disabled={disabled}>
        <SelectTrigger id={id} size="sm" className="w-36">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All</SelectItem>
          {Object.entries(options).map(([key, text]) => (
            <SelectItem key={key} value={key}>
              {text}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
    </div>
  );
}

/** Page numbers around the current page: 1 … 4 5 6 … 12. */
function pageList(page: number, pages: number): (number | "gap")[] {
  const wanted = new Set([1, pages, page - 1, page, page + 1].filter((p) => p >= 1 && p <= pages));
  const sorted = [...wanted].sort((a, b) => a - b);
  const out: (number | "gap")[] = [];
  sorted.forEach((p, i) => {
    if (i > 0 && p - sorted[i - 1] > 1) out.push("gap");
    out.push(p);
  });
  return out;
}

const TH = "h-10 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export default function ClientsPage() {
  // useSearchParams needs a Suspense boundary for the static build.
  return (
    <Suspense>
      <ClientsList />
    </Suspense>
  );
}

function ClientsList() {
  const router = useRouter();
  // The top bar's search opens this page as /clients?q=…
  const urlParams = useSearchParams();
  const urlQuery = urlParams.get("q") ?? "";
  const searchNonce = urlParams.get("n") ?? "";
  const { can } = usePermissions();
  const canCreate = can("create_client");
  const [creating, setCreating] = useState(false);
  const [search, setSearch] = useState(urlQuery);
  useEffect(() => setSearch(urlQuery), [urlQuery, searchNonce]);
  const [status, setStatus] = useState(ALL);
  const [line, setLine] = useState(ALL);
  const [page, setPage] = useState(1);
  const q = useDebounced(search.trim());

  useEffect(() => setPage(1), [q, status, line]);

  const params: ClientsListClientsParams = {
    page,
    page_size: PAGE_SIZE,
    sort: "name",
    ...(q ? { q } : {}),
    ...(status !== ALL ? { status: status as ClientsListClientsParams["status"] } : {}),
    ...(line !== ALL ? { business_line: line as ClientsListClientsParams["business_line"] } : {}),
  };
  const clients = useClientsListClients(params, { query: { placeholderData: (prev) => prev } });
  const rows = clients.data?.data ?? [];
  const total = Number(clients.data?.meta?.total ?? 0);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const first = total === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const last = Math.min(page * PAGE_SIZE, total);
  const filtered = Boolean(q) || status !== ALL || line !== ALL;
  const noClientsAtAll = clients.isSuccess && total === 0 && !filtered;
  // A page past the end (clients deleted meanwhile): go back to the last page.
  useEffect(() => {
    if (clients.isSuccess && page > pages) setPage(pages);
  }, [clients.isSuccess, page, pages]);
  const plural = (n: number) => `${n} ${n === 1 ? "client" : "clients"}`;

  const newClientButton = canCreate ? (
    <Button onClick={() => setCreating(true)}>
      <Plus className="size-4" />
      New client
    </Button>
  ) : null;

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex items-baseline gap-3">
          <h1 className="text-2xl font-semibold tracking-tight">Clients</h1>
          {clients.isSuccess && !filtered ? (
            <span className="text-xs text-muted-foreground tabular-nums">{plural(total)}</span>
          ) : null}
        </div>
        {newClientButton}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-1 flex-wrap items-center gap-3">
          <div className="relative w-full max-w-xs">
            <Search aria-hidden="true" className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              type="search"
              aria-label="Search clients"
              placeholder="Filter by name or Client ID…"
              className="h-9 pl-9"
              value={search}
              disabled={noClientsAtAll}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <Filter id="status-filter" label="Status" value={status} onChange={setStatus}
            options={CLIENT_STATUS_LABEL} disabled={noClientsAtAll} />
          <Filter id="line-filter" label="Business line" value={line} onChange={setLine}
            options={BUSINESS_LINE_LABEL} disabled={noClientsAtAll} />
        </div>
        {clients.isSuccess ? (
          <span className="text-xs text-muted-foreground tabular-nums">
            {filtered ? `${plural(total)} found` : plural(total)}
          </span>
        ) : null}
      </div>

      {clients.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading clients…</p>
      ) : clients.isError ? (
        <p className="text-sm text-destructive" role="alert">Clients could not be loaded.</p>
      ) : noClientsAtAll ? (
        <section
          aria-label="No clients"
          className="flex flex-col items-center justify-center gap-4 rounded-lg border border-dashed bg-muted/30 px-8 py-16 text-center"
        >
          <Users aria-hidden="true" className="size-7 text-muted-foreground" />
          <p className="text-sm text-muted-foreground">
            {canCreate
              ? "No clients yet - create one to get started."
              : "No clients yet. They appear here once the research team adds them."}
          </p>
          {newClientButton}
        </section>
      ) : rows.length === 0 ? (
        <div className="grid justify-items-center gap-1 rounded-lg border border-dashed px-8 py-12 text-center">
          <p className="text-sm font-medium">No clients match.</p>
          <p className="text-sm text-muted-foreground">Try another name, Client ID or filter.</p>
        </div>
      ) : (
        <section aria-label="Clients directory" className="grid gap-4">
          <div className="overflow-x-auto border-t">
            <table className="w-full border-collapse">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th scope="col" className={TH}>Client ID</th>
                  <th scope="col" className={TH}>Client name</th>
                  <th scope="col" className={TH}>Business lines</th>
                  <th scope="col" className={TH}>RM</th>
                  <th scope="col" className={cn(TH, "text-right")}>Advised AUM (₹ Cr)</th>
                  <th scope="col" className={cn(TH, "text-right")}>Return FYTD</th>
                  <th scope="col" className={TH}>Last updated</th>
                  <th scope="col" className={TH}>Data health</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((c) => (
                  <tr
                    key={c.id}
                    onClick={(e) => {
                      // Leave Ctrl/Cmd-click and selecting text to copy to the browser.
                      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
                      if (window.getSelection()?.toString()) return;
                      router.push(`/clients/${c.id}`);
                    }}
                    className="cursor-pointer border-b transition-colors hover:bg-muted/50"
                  >
                    <td className={cn(TD, "font-medium tabular-nums")}>{c.clientCode}</td>
                    <td className={TD}>
                      <Link href={`/clients/${c.id}`} className="outline-none hover:underline focus-visible:underline"
                        onClick={(e) => e.stopPropagation()}>
                        {c.name}
                      </Link>
                      {c.status !== "active" ? (
                        <span className="ml-2 text-xs text-muted-foreground">
                          {CLIENT_STATUS_LABEL[c.status] ?? c.status}
                        </span>
                      ) : null}
                    </td>
                    <td className={TD}><BusinessLineBadges lines={c.businessLines} /></td>
                    <td className={cn(TD, "text-muted-foreground")}>{c.relationshipManager?.fullName ?? "—"}</td>
                    <td className={cn(TD, "text-right tabular-nums")}>—</td>
                    <td className={cn(TD, "text-right text-muted-foreground tabular-nums")}>—</td>
                    <td className={cn(TD, "text-xs text-muted-foreground tabular-nums")}>
                      {formatDate(c.updatedAt ?? c.createdAt)}
                    </td>
                    <td className={TD}><DataHealth /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <footer className="flex flex-wrap items-center justify-between gap-3">
            <span className="text-xs text-muted-foreground tabular-nums" aria-live="polite">
              {`Showing ${first}–${last} of ${plural(total)}`}
            </span>
            {pages > 1 ? (
              <nav aria-label="Pagination" className="flex items-center gap-1">
                <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
                  Previous
                </Button>
                {pageList(page, pages).map((p, i) =>
                  p === "gap" ? (
                    <span key={`gap-${i}`} className="px-1 text-xs text-muted-foreground">…</span>
                  ) : (
                    <Button key={p} variant="outline" size="sm"
                      className={cn("w-8 px-0 tabular-nums", p === page && "border-foreground")}
                      aria-current={p === page ? "page" : undefined}
                      aria-label={`Page ${p}`} onClick={() => setPage(p)}>
                      {p}
                    </Button>
                  ),
                )}
                <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>
                  Next
                </Button>
              </nav>
            ) : null}
          </footer>
        </section>
      )}

      {canCreate ? <NewClientDialog open={creating} onOpenChange={setCreating} /> : null}
    </div>
  );
}
