"use client";

// Client advisory (PLAN.md §15 screen 9): review notes, action plan, allocation plans, data
// requests and reconciliation notes. Reconciliation notes are internal: the tab is for Analyst
// and Admin only. Analyst and Admin add, edit and archive; a Viewer reads.
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { useClientsGetClient } from "@/api/generated/intelbook";
import { ActionPlanTab, DataRequestsTab, ReconciliationTab, ReviewNotesTab } from "@/components/advisory/AdvisoryTabs";
import { PlansTab } from "@/components/advisory/PlansTab";
import { ViewsTab } from "@/components/advisory/ViewsTab";
import { TabStrip } from "@/components/common/TabStrip";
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
  // ?tab=actions opens that tab: the boards of all clients link here.
  const asked = useSearchParams()?.get("tab");
  const [active, setActive] = useState<TabId>(tabs.find((t) => t.id === asked)?.id ?? "review");
  const name = client.data?.data.name;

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

      <TabStrip label="Advisory sections" tabs={tabs} active={active} onChange={setActive} />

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
