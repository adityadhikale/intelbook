"use client";

// Client advisory (PLAN.md §15 screen 9): review notes, action plan, allocation plans, data
// requests and reconciliation notes. Reconciliation notes are internal: the tab is for Analyst
// and Admin only. Analyst and Admin add, edit and archive; a Viewer reads.
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useRef, useState, type KeyboardEvent } from "react";

import { useClientsGetClient } from "@/api/generated/intelbook";
import { ActionPlanTab, DataRequestsTab, ReconciliationTab, ReviewNotesTab } from "@/components/advisory/AdvisoryTabs";
import { PlansTab } from "@/components/advisory/PlansTab";
import { ViewsTab } from "@/components/advisory/ViewsTab";
import { usePermissions } from "@/hooks/usePermissions";

const TABS = [
  { id: "review", label: "Review notes" },
  { id: "actions", label: "Action plan" },
  { id: "plans", label: "Allocation plans" },
  { id: "views", label: "Client views" },
  { id: "requests", label: "Data requests" },
  { id: "recon", label: "Reconciliation notes" },
] as const;
type TabId = (typeof TABS)[number]["id"];

export function AdvisoryView({ clientId }: { clientId: string }) {
  const { can } = usePermissions();
  const client = useClientsGetClient(clientId, { query: { meta: { silent: true } } });
  const canWrite = can("write_advisory");
  const tabs = TABS.filter((t) => t.id !== "recon" || can("view_reconciliation_notes"));
  const [active, setActive] = useState<TabId>("review");
  const refs = useRef<Record<string, HTMLButtonElement | null>>({});
  const name = client.data?.data.name;

  function move(e: KeyboardEvent, index: number) {
    const to = e.key === "ArrowRight" ? index + 1 : e.key === "ArrowLeft" ? index - 1 : null;
    if (to === null) return;
    e.preventDefault();
    const next = tabs[(to + tabs.length) % tabs.length];
    setActive(next.id);
    refs.current[next.id]?.focus();
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href={`/clients/${clientId}`} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {name ?? "Client"}
        </Link>
        <h1 className="text-2xl font-semibold">Advisory</h1>
        {canWrite ? null : (
          <p className="text-sm text-muted-foreground">You can read advisory content. Analysts and Admins edit it.</p>
        )}
      </div>

      <div role="tablist" aria-label="Advisory sections" className="flex flex-wrap gap-1 border-b">
        {tabs.map((t, i) => (
          <button
            key={t.id}
            ref={(el) => { refs.current[t.id] = el; }}
            role="tab"
            id={`tab-${t.id}`}
            aria-selected={active === t.id}
            aria-controls={`panel-${t.id}`}
            tabIndex={active === t.id ? 0 : -1}
            onClick={() => setActive(t.id)}
            onKeyDown={(e) => move(e, i)}
            className={`-mb-px border-b-2 px-3 py-2 text-sm ${active === t.id ? "border-primary font-medium" : "border-transparent text-muted-foreground hover:text-foreground"}`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <div role="tabpanel" id={`panel-${active}`} aria-labelledby={`tab-${active}`}>
        {active === "review" ? <ReviewNotesTab clientId={clientId} canWrite={canWrite} /> : null}
        {active === "actions" ? <ActionPlanTab clientId={clientId} canWrite={canWrite} /> : null}
        {active === "plans" ? <PlansTab clientId={clientId} canWrite={canWrite} /> : null}
        {active === "views" ? <ViewsTab clientId={clientId} canWrite={canWrite} /> : null}
        {active === "requests" ? <DataRequestsTab clientId={clientId} canWrite={canWrite} /> : null}
        {active === "recon" ? <ReconciliationTab clientId={clientId} canWrite={canWrite} /> : null}
      </div>
    </div>
  );
}
