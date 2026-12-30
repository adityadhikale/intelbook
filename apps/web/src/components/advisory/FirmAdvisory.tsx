"use client";

// Advisory across all clients (PLAN.md M7): the firm views, every client's actions by status,
// what is still awaited from clients, and what the clients hold together.
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import {
  useBoardsFirmActionItems, useBoardsFirmDataRequests, usePortfolioFirmConcentration,
} from "@/api/generated/intelbook";
import { FirmViews } from "@/components/advisory/FirmViews";
import { Due, StatusBoard } from "@/components/advisory/StatusBoard";
import { TabStrip } from "@/components/common/TabStrip";
import { Weights, WithoutHouse } from "@/components/portfolio/Concentration";
import { Badge } from "@/components/ui/badge";
import { usePermissions } from "@/hooks/usePermissions";
import { ACTION_STATUS_LABEL, BREACH_LABEL, PRIORITY_LABEL, REQUEST_STATUS_LABEL, word } from "@/lib/advisory";
import { formatDate } from "@/lib/format";
import { ASSET_CLASS_LABEL, percent, rupees } from "@/lib/portfolio";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm";
const TABS = [
  { id: "views", label: "Firm views" },
  { id: "actions", label: "Actions" },
  { id: "requests", label: "Data requests" },
  { id: "concentration", label: "Concentration" },
] as const;
type TabId = (typeof TABS)[number]["id"];
const silent = { query: { meta: { silent: true } } };

const Loading = ({ failed }: { failed: boolean }) =>
  failed ? (
    <p className="text-sm text-destructive" role="alert">This could not be loaded.</p>
  ) : (
    <p className="text-sm text-muted-foreground" role="status">Loading…</p>
  );
const Empty = ({ children }: { children: string }) => (
  <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">{children}</p>
);

function Actions() {
  const q = useBoardsFirmActionItems(silent);
  const [owner, setOwner] = useState("");
  const [late, setLate] = useState(false);
  if (!q.data) return <Loading failed={q.isError} />;
  const all = q.data.data;
  const owners = [...new Set(all.map((a) => a.ownerName).filter((o): o is string => !!o))].sort();
  const rows = all.filter((a) => (!owner || a.ownerName === owner) && (!late || a.overdue));
  if (all.length === 0) return <Empty>No actions for any client.</Empty>;
  return (
    <section aria-label="Actions of all clients" className="grid gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <select aria-label="Owner" value={owner} onChange={(e) => setOwner(e.target.value)} className="h-9 rounded-md border bg-background px-2 text-sm">
          <option value="">All owners</option>
          {owners.map((o) => <option key={o} value={o}>{o}</option>)}
        </select>
        <label className="flex items-center gap-2 text-sm text-muted-foreground">
          <input type="checkbox" checked={late} onChange={(e) => setLate(e.target.checked)} />
          Overdue only ({all.filter((a) => a.overdue).length})
        </label>
        <span className="ml-auto text-xs text-muted-foreground">Done and dropped actions stay here for 30 days.</span>
      </div>
      <StatusBoard
        label="Actions by status" statuses={ACTION_STATUS_LABEL} rows={rows}
        card={(a) => (
          <>
            <Link href={`/clients/${a.clientId}/advisory?tab=actions`} className="font-medium underline-offset-2 hover:underline">{a.title}</Link>
            <span className="text-xs">{a.clientName} <span className="text-muted-foreground">{a.clientCode}</span></span>
            <span className="text-xs">
              {a.dueDate ? <Due text={formatDate(a.dueDate)} overdue={a.overdue} /> : <span className="text-muted-foreground">{a.timing ?? "No due date"}</span>}
            </span>
            <span className="text-xs text-muted-foreground">
              {[a.ownerName ?? "No owner", a.priority ? `${word(PRIORITY_LABEL, a.priority)} priority` : null].filter(Boolean).join(" · ")}
            </span>
          </>
        )}
      />
    </section>
  );
}

function Requests() {
  const q = useBoardsFirmDataRequests(silent);
  if (!q.data) return <Loading failed={q.isError} />;
  const rows = q.data.data;
  if (rows.length === 0) return <Empty>No data requests for any client.</Empty>;
  return (
    <div className="grid gap-2">
      <p className="text-xs text-muted-foreground">Received and closed requests stay here for 30 days.</p>
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full border-collapse" aria-label="Data requests of all clients">
          <thead>
            <tr className="border-b bg-muted/60">
              {["Client", "Item", "Status", "Requested", "Due"].map((h) => <th key={h} className={TH}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id} className="border-b last:border-0">
                <td className={TD}>
                  <Link href={`/clients/${r.clientId}/advisory?tab=requests`} className="font-medium underline-offset-2 hover:underline">{r.clientName}</Link>
                  <span className="ml-2 text-xs text-muted-foreground">{r.clientCode}</span>
                </td>
                <td className={TD}>{r.item}</td>
                <td className={TD}><Badge variant="outline" className="font-normal">{word(REQUEST_STATUS_LABEL, r.status)}</Badge></td>
                <td className={TD}>{r.requestedOn ? formatDate(r.requestedOn) : "—"}</td>
                <td className={TD}>{r.dueDate ? <Due text={formatDate(r.dueDate)} overdue={r.overdue} /> : "—"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Concentration() {
  const q = usePortfolioFirmConcentration(silent);
  if (!q.data) return <Loading failed={q.isError} />;
  const c = q.data.data;
  if (c.positions.length === 0) return <Empty>No client has advised holdings today.</Empty>;
  const limits = [
    c.limits.stockPct ? `single stock ${percent(c.limits.stockPct)}` : null,
    c.limits.sectorPct ? `sector ${percent(c.limits.sectorPct)}` : null,
    c.limits.fundHousePct ? `fund house ${percent(c.limits.fundHousePct)}` : null,
  ].filter(Boolean);
  return (
    <div className="grid gap-6">
      <p className="text-sm text-muted-foreground">
        {c.clients} {c.clients === 1 ? "client" : "clients"} · {rupees(c.grossValue)} · as of {formatDate(c.asOfDate)}. {c.basis}
      </p>
      <section aria-label="Clients above a limit" className="grid gap-2">
        <h2 className="text-base font-semibold">Clients above a limit</h2>
        <p className="text-xs text-muted-foreground">
          {limits.length > 0 ? `Limits for each client: ${limits.join(", ")}.` : "No limit is set. An Admin sets them in Settings."}
        </p>
        {limits.length === 0 ? null : c.breaches.length === 0 ? (
          <Empty>No client is above a limit.</Empty>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full border-collapse" aria-label="Clients above a limit">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th className={TH}>Client</th><th className={TH}>Limit</th><th className={TH}>What</th>
                  <th className={`${TH} text-right`}>Share</th><th className={`${TH} text-right`}>Limit %</th>
                </tr>
              </thead>
              <tbody>
                {c.breaches.map((b) => (
                  <tr key={`${b.clientId}-${b.kind}-${b.name}`} className="border-b last:border-0">
                    <td className={TD}>
                      <Link href={`/clients/${b.clientId}/consolidated`} className="font-medium underline-offset-2 hover:underline">{b.clientName}</Link>
                      <span className="ml-2 text-xs text-muted-foreground">{b.clientCode}</span>
                    </td>
                    <td className={TD}>{word(BREACH_LABEL, b.kind)}</td>
                    <td className={TD}>{b.name}</td>
                    <td className={`${TD} text-right font-medium tabular-nums text-amber-700`}>{percent(b.weightPct)}</td>
                    <td className={`${TD} text-right tabular-nums`}>{percent(b.limitPct)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <section aria-label="Held across clients" className="grid gap-2">
        <h2 className="text-base font-semibold">
          Held across clients
          <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">
            {c.positions.length < c.instruments ? `largest ${c.positions.length} of ${c.instruments}` : c.instruments}
          </span>
        </h2>
        <div className="max-h-[60vh] overflow-auto rounded-lg border">
          <table className="w-full border-collapse" aria-label="Held across clients">
            <thead className="sticky top-0 bg-background">
              <tr className="border-b bg-muted/60">
                <th className={TH}>Instrument</th><th className={TH}>Class</th><th className={TH}>Sector or fund house</th>
                <th className={`${TH} text-right`}>Clients</th><th className={`${TH} text-right`}>Accounts</th>
                <th className={`${TH} text-right`}>Value</th><th className={`${TH} text-right`}>Share</th>
              </tr>
            </thead>
            <tbody>
              {c.positions.map((p) => (
                <tr key={p.instrumentId} className="border-b last:border-0">
                  <td className={TD}>
                    <Link href={`/instruments/${p.instrumentId}`} className="font-medium underline-offset-2 hover:underline">{p.name}</Link>
                  </td>
                  <td className={TD}>{ASSET_CLASS_LABEL[p.assetClass] ?? p.assetClass}</td>
                  <td className={TD}>{p.fundHouse ?? p.sector ?? "—"}</td>
                  <td className={`${TD} text-right tabular-nums`}>{p.clients}</td>
                  <td className={`${TD} text-right tabular-nums`}>{p.accounts}</td>
                  <td className={`${TD} text-right tabular-nums`}>{rupees(p.value)}</td>
                  <td className={`${TD} text-right tabular-nums`}>{percent(p.weightPct, 1)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <WithoutHouse count={c.fundsWithoutHouse} />
      <div className="grid gap-3 lg:grid-cols-2">
        <Weights head="Sector" rows={c.sectors} />
        <Weights head="Fund house" rows={c.fundHouses} />
      </div>
    </div>
  );
}

export function FirmAdvisory() {
  const { can } = usePermissions();
  const router = useRouter();
  const asked = useSearchParams()?.get("tab");
  const active: TabId = TABS.find((t) => t.id === asked)?.id ?? "views";
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-1">
        <h1 className="text-2xl font-semibold">Advisory</h1>
        <p className="text-sm text-muted-foreground">CREST&apos;s views and the advisory work of all clients.</p>
      </div>
      <TabStrip label="Advisory of all clients" tabs={TABS} active={active} onChange={(id) => router.replace(`/advisory?tab=${id}`)} />
      <div role="tabpanel" id={`panel-${active}`} aria-labelledby={`tab-${active}`}>
        {active === "views" ? <FirmViews canWrite={can("write_advisory")} /> : null}
        {active === "actions" ? <Actions /> : null}
        {active === "requests" ? <Requests /> : null}
        {active === "concentration" ? <Concentration /> : null}
      </div>
    </div>
  );
}
