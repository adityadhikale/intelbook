"use client";

// Account page (PLAN.md §15 screen 6): the account's details, its client investments and fee
// terms. Holdings and snapshots join in later slices. Analyst and Admin edit; a Viewer sees the External Ref masked.
import { ArrowLeft, Pencil } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useAccountsGetAccount } from "@/api/generated/intelbook";
import { SnapshotTimeline } from "@/components/accounts/SnapshotTimeline";
import { AccountDialog } from "@/components/accounts/AccountDialog";
import { InvestmentsSection } from "@/components/investments/InvestmentsSection";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { ACCOUNT_STATUS_LABEL, ACCOUNT_TYPE_LABEL } from "@/lib/accounts";
import { label } from "@/lib/clients";
import { formatDate, formatDateTime } from "@/lib/format";
import { toApiError } from "@/services/api";

function Detail({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function AccountOverview({ clientId, accountId }: { clientId: string; accountId: string }) {
  const { can } = usePermissions();
  const query = useAccountsGetAccount(accountId, { query: { meta: { silent: true } } });
  const [editing, setEditing] = useState(false);

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading account…</p>;
  }
  const a = query.data?.data;
  // An account under another client's URL is treated as not found.
  if (query.isError || !a || a.clientId !== clientId) {
    const status = query.isError ? toApiError(query.error).status : 404;
    const notFound = !query.isError || [404, 422].includes(status);
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">{notFound ? "Account not found" : "Account could not be loaded"}</h1>
        <p className="text-sm text-muted-foreground">{notFound ? "It may have been deleted." : "Try again in a moment."}</p>
        <Link href={`/clients/${clientId}`} className="text-sm underline">Back to the client</Link>
      </div>
    );
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href={`/clients/${clientId}`} className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          {a.clientCode}
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-2xl font-semibold tabular-nums">{a.accountCode}</h1>
            <span className="text-muted-foreground">{a.label ?? a.provider}</span>
            <Badge variant={a.status === "active" ? "default" : "outline"} className="font-normal">
              {label(ACCOUNT_STATUS_LABEL, a.status)}
            </Badge>
            {a.isAdvised ? null : <Badge variant="outline" className="font-normal">Memo</Badge>}
          </div>
          {can("edit_in_portal") ? (
            <Button variant="outline" onClick={() => setEditing(true)}>
              <Pencil className="size-4" />
              Edit account
            </Button>
          ) : null}
        </div>
      </div>

      <section aria-label="Account details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="Holder">
            <Link href={`/clients/${clientId}/holders/${a.holderId}`} className="hover:underline">
              {a.holderCode} · {a.holderName}
            </Link>
          </Detail>
          <Detail term="Type">{label(ACCOUNT_TYPE_LABEL, a.accountType)}</Detail>
          <Detail term="Provider">{a.provider}</Detail>
          <Detail term="Product">
            {a.productId ? (
              <Link href={`/products/${a.productId}`} className="hover:underline">{a.productName}</Link>
            ) : (
              "—"
            )}
          </Detail>
          <Detail term="Currency">{a.currency}</Detail>
          <Detail term="External Ref"><span className="font-mono tabular-nums">{a.externalRef ?? "—"}</span></Detail>
          <Detail term="Depository">{a.depository ?? "—"}</Detail>
          <Detail term="DP ID"><span className="font-mono tabular-nums">{a.dpId ?? "—"}</span></Detail>
          <Detail term="Sleeve">{a.sleeve ?? "—"}</Detail>
          <Detail term="Opened on">{formatDate(a.openedOn)}</Detail>
          <Detail term="Closed on">{formatDate(a.closedOn)}</Detail>
          <Detail term="Created">{formatDateTime(a.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(a.updatedAt ?? a.createdAt)}</Detail>
          <div className="col-span-2 md:col-span-4">
            <Detail term="Notes">{a.notes ?? "—"}</Detail>
          </div>
        </dl>
      </section>

      <InvestmentsSection accountId={accountId} />

      <section className="grid gap-2" aria-label="Holdings">
        <h2 className="text-base font-semibold">Holdings</h2>
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No holdings yet.</p>
      </section>

      <SnapshotTimeline accountId={accountId} />

      {can("edit_in_portal") ? (
        <AccountDialog open={editing} onOpenChange={setEditing} clientId={clientId} account={a} />
      ) : null}
    </div>
  );
}
