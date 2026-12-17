"use client";

// Accounts on the Client Overview and on a holder's page (PLAN.md §15 screens 5 and 7): code,
// holder, type, provider, currency, advised and status, each code opening the account's page.
// Analyst and Admin add accounts here.
import { Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useAccountsListAccounts, useHoldersListHolders } from "@/api/generated/intelbook";
import { AccountDialog } from "@/components/accounts/AccountDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { ACCOUNT_STATUS_LABEL, ACCOUNT_TYPE_LABEL } from "@/lib/accounts";
import { label } from "@/lib/clients";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function AccountsSection({ clientId, holderId }: { clientId: string; holderId?: string }) {
  const { can } = usePermissions();
  const [adding, setAdding] = useState(false);
  const accounts = useAccountsListAccounts(clientId);
  const holders = useHoldersListHolders(clientId);
  const rows = (accounts.data?.data ?? []).filter((a) => !holderId || a.holderId === holderId);
  // An account sits under a holder, so there must be one first.
  const noHolders = holders.isSuccess && holders.data.data.length === 0;

  return (
    <section aria-label="Accounts" className="grid content-start gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          Accounts
          {rows.length > 0 ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{rows.length}</span>
          ) : null}
        </h2>
        {can("create_client") ? (
          <Button size="sm" variant="outline" onClick={() => setAdding(true)} disabled={noHolders}>
            <Plus className="size-4" />
            Add account
          </Button>
        ) : null}
      </div>
      {accounts.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading accounts…</p>
      ) : accounts.isError ? (
        <p className="text-sm text-destructive" role="alert">Accounts could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          {noHolders
            ? "No accounts yet. Add a holder first; every account sits under a holder."
            : "No accounts yet. Add the demat, PMS, fund and bank accounts where this holder's assets sit."}
        </p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Account Code</th>
                {holderId ? null : <th scope="col" className={TH}>Holder</th>}
                <th scope="col" className={TH}>Type</th>
                <th scope="col" className={TH}>Provider</th>
                <th scope="col" className={TH}>Currency</th>
                <th scope="col" className={TH}>Advised</th>
                <th scope="col" className={TH}>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((a) => (
                <tr key={a.id} className="border-b last:border-0">
                  <td className={`${TD} font-medium tabular-nums`}>
                    <Link href={`/clients/${clientId}/accounts/${a.id}`} className="hover:underline">
                      {a.accountCode}
                    </Link>
                  </td>
                  {holderId ? null : <td className={TD}>{a.holderCode}</td>}
                  <td className={TD}>{label(ACCOUNT_TYPE_LABEL, a.accountType)}</td>
                  <td className={TD}>{a.provider}</td>
                  <td className={`${TD} text-muted-foreground`}>{a.currency}</td>
                  <td className={TD}>
                    {a.isAdvised ? "Yes" : <Badge variant="outline" className="font-normal">Memo</Badge>}
                  </td>
                  <td className={`${TD} text-muted-foreground`}>{label(ACCOUNT_STATUS_LABEL, a.status)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {can("create_client") ? (
        <AccountDialog open={adding} onOpenChange={setAdding} clientId={clientId} holderId={holderId} />
      ) : null}
    </section>
  );
}
