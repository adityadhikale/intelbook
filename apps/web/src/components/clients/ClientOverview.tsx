"use client";

// Client Overview (PLAN.md §15 screen 5), first version: the client's details and business
// lines and holders, with the portfolio figures, the returns and the advisory work in hand.
import { ArrowLeft, ClipboardList, FileText, Layers, TrendingUp } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useClientsGetClient } from "@/api/generated/intelbook";
import { ClientAdvisory } from "@/components/clients/ClientAdvisory";
import { BusinessLineBadges, ClientStatusBadge } from "@/components/clients/ClientBadges";
import { AccountsSection } from "@/components/accounts/AccountsSection";
import { HoldersSection } from "@/components/holders/HoldersSection";
import { ClientReturns } from "@/components/performance/ClientReturns";
import { CLIENT_TYPE_LABEL, label, RISK_PROFILE_LABEL } from "@/lib/clients";
import { formatDate, formatDateTime } from "@/lib/format";
import { useAsOfDate } from "@/components/portfolio/AsOfDate";
import { PortfolioPanel } from "@/components/portfolio/PortfolioPanel";
import { ClientReports } from "@/components/reports/ClientReports";
import { ReportDialog } from "@/components/reports/ReportDialog";
import { Button } from "@/components/ui/button";
import { TemplateMenu } from "@/components/uploads/TemplateMenu";
import { usePermissions } from "@/hooks/usePermissions";
import { cn } from "@/lib/utils";
import { toApiError } from "@/services/api";

function Detail({ term, className, children }: { term: string; className?: string; children: React.ReactNode }) {
  return (
    <div className={cn("grid gap-0.5", className)}>
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function ClientOverview({ id }: { id: string }) {
  const query = useClientsGetClient(id, { query: { meta: { silent: true } } });
  const { can } = usePermissions();
  const [asOf] = useAsOfDate();
  const [reporting, setReporting] = useState(false);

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
          <div className="flex flex-wrap items-center gap-2">
            <Button asChild size="sm" variant="outline">
              <Link href={`/clients/${c.id}/performance`}>
                <TrendingUp className="size-4" />
                Performance
              </Link>
            </Button>
            <Button asChild size="sm" variant="outline">
              <Link href={`/clients/${c.id}/consolidated`}>
                <Layers className="size-4" />
                Consolidated holdings
              </Link>
            </Button>
            <Button asChild size="sm" variant="outline">
              <Link href={`/clients/${c.id}/advisory`}>
                <ClipboardList className="size-4" />
                Advisory
              </Link>
            </Button>
            {can("generate_reports") ? (
              <Button size="sm" variant="outline" onClick={() => setReporting(true)}>
                <FileText className="size-4" />
                Generate report
              </Button>
            ) : null}
            {can("edit_in_portal") ? <TemplateMenu clientId={c.id} /> : null}
          </div>
        </div>
        <BusinessLineBadges lines={c.businessLines} />
      </div>

      <PortfolioPanel clientId={c.id} />
      <ClientReturns clientId={c.id} />
      {can("view_advisory") ? <ClientAdvisory clientId={c.id} /> : null}

      <section aria-label="Client details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="Client type">{label(CLIENT_TYPE_LABEL, c.clientType)}</Detail>
          <Detail term="Relationship manager">{c.relationshipManager?.fullName ?? "—"}</Detail>
          <Detail term="Risk profile">{label(RISK_PROFILE_LABEL, c.riskProfile)}</Detail>
          <Detail term="Onboarding date">{formatDate(c.onboardingDate)}</Detail>
          <Detail term="Created">{formatDateTime(c.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(c.updatedAt ?? c.createdAt)}</Detail>
          <Detail term="Notes" className="col-span-2">{c.notes ?? "—"}</Detail>
        </dl>
      </section>

      <HoldersSection clientId={c.id} />
      <AccountsSection clientId={c.id} />
      {can("generate_reports") ? <ClientReports clientId={c.id} /> : null}
      {reporting ? (
        <ReportDialog
          client={{ id: c.id, name: c.name, clientCode: c.clientCode }}
          asOf={asOf}
          onClose={() => setReporting(false)}
        />
      ) : null}
    </div>
  );
}
