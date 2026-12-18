"use client";

// Client Overview (PLAN.md §15 screen 5), first version: the client's details and business
// lines and holders. KPI tiles stay empty until holdings exist; accounts arrive next.
import { ArrowLeft } from "lucide-react";
import Link from "next/link";

import { useClientsGetClient } from "@/api/generated/intelbook";
import { BusinessLineBadges, ClientStatusBadge } from "@/components/clients/ClientBadges";
import { AccountsSection } from "@/components/accounts/AccountsSection";
import { HoldersSection } from "@/components/holders/HoldersSection";
import { CLIENT_TYPE_LABEL, label, RISK_PROFILE_LABEL } from "@/lib/clients";
import { formatDate, formatDateTime } from "@/lib/format";
import { TemplateMenu } from "@/components/uploads/TemplateMenu";
import { usePermissions } from "@/hooks/usePermissions";
import { toApiError } from "@/services/api";

const KPIS = ["Advised net worth", "Invested", "P&L", "Return on cost"];

function Detail({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function ClientOverview({ id }: { id: string }) {
  const query = useClientsGetClient(id, { query: { meta: { silent: true } } });
  const { can } = usePermissions();

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading client…</p>;
  }
  if (query.isError || !query.data) {
    const notFound = query.isError && [404, 422].includes(toApiError(query.error).status);
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">{notFound ? "Client not found" : "Client could not be loaded"}</h1>
        <p className="text-sm text-muted-foreground">
          {notFound ? "It may have been deleted." : "Try again in a moment."}
        </p>
        <Link href="/clients" className="text-sm underline">Back to clients</Link>
      </div>
    );
  }

  const c = query.data.data;
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href="/clients" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          Clients
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
            <h1 className="text-2xl font-semibold">{c.name}</h1>
            <span className="tabular-nums text-muted-foreground">{c.clientCode}</span>
            <ClientStatusBadge status={c.status} />
          </div>
          {can("edit_in_portal") ? <TemplateMenu clientId={c.id} /> : null}
        </div>
        <BusinessLineBadges lines={c.businessLines} />
      </div>

      <section aria-label="Key figures" className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {KPIS.map((kpi) => (
          <div key={kpi} className="grid gap-1 rounded-lg border p-4">
            <span className="text-xs text-muted-foreground">{kpi}</span>
            <span className="text-xl font-semibold tabular-nums">—</span>
            <span className="text-xs text-muted-foreground">No holdings yet</span>
          </div>
        ))}
      </section>

      <section aria-label="Client details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="Client type">{label(CLIENT_TYPE_LABEL, c.clientType)}</Detail>
          <Detail term="Relationship manager">{c.relationshipManager?.fullName ?? "—"}</Detail>
          <Detail term="Risk profile">{label(RISK_PROFILE_LABEL, c.riskProfile)}</Detail>
          <Detail term="Onboarding date">{formatDate(c.onboardingDate)}</Detail>
          <Detail term="Created">{formatDateTime(c.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(c.updatedAt ?? c.createdAt)}</Detail>
          <div className="col-span-2">
            <Detail term="Notes">{c.notes ?? "—"}</Detail>
          </div>
        </dl>
      </section>

      <HoldersSection clientId={c.id} />
      <AccountsSection clientId={c.id} />
    </div>
  );
}
