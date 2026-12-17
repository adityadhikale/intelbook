"use client";

// An account's client investments and their fee terms (PLAN.md §15 screen 6, M8). Analyst and
// Admin add and edit investments and add fee terms; every role reads.
import { Pencil, Plus, Trash2 } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  getProductsListAccountFeesQueryKey,
  productsAddAccountFees,
  productsDeleteInvestment,
  useProductsListAccountFees,
  useProductsListInvestments,
} from "@/api/generated/intelbook";
import type { InvestmentOut } from "@/api/generated/model";
import { FeeDialog } from "@/components/fees/FeeDialog";
import { FeeTerms } from "@/components/fees/FeeTerms";
import { InvestmentDialog } from "@/components/investments/InvestmentDialog";
import { Badge } from "@/components/ui/badge";
import { FormError, FormField } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { formatDate } from "@/lib/format";
import { INVESTMENT_STATUS_LABEL, formatAmount } from "@/lib/products";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function InvestmentsSection({ accountId }: { accountId: string }) {
  const { can } = usePermissions();
  const queryClient = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<InvestmentOut | undefined>();
  const [addingFees, setAddingFees] = useState(false);
  const [removing, setRemoving] = useState<InvestmentOut | undefined>();
  const [reason, setReason] = useState("");
  const [removeError, setRemoveError] = useState<string | null>(null);
  const [removeBusy, setRemoveBusy] = useState(false);
  const investments = useProductsListInvestments(accountId);
  const fees = useProductsListAccountFees(accountId, { query: { meta: { silent: true } } });
  const rows = investments.data?.data ?? [];
  const names = new Map(rows.map((i) => [i.id, `${i.productName} (${formatDate(i.startDate)})`]));
  const writer = can("edit_in_portal");

  return (
    <>
      <section aria-label="Investments" className="grid content-start gap-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold">
            Investments
            {rows.length > 0 ? (
              <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{rows.length}</span>
            ) : null}
          </h2>
          {writer ? (
            <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
              <Plus className="size-4" />
              Add investment
            </Button>
          ) : null}
        </div>
        {investments.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading investments…</p>
        ) : investments.isError ? (
          <p className="text-sm text-destructive" role="alert">Investments could not be loaded.</p>
        ) : rows.length === 0 ? (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
            No investments yet. Add the products this account is invested in.
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full border-collapse">
              <thead>
                <tr className="border-b bg-muted/60">
                  <th scope="col" className={TH}>Product</th>
                  <th scope="col" className={TH}>Start</th>
                  <th scope="col" className={TH}>End</th>
                  <th scope="col" className={TH}>Committed</th>
                  <th scope="col" className={TH}>Subscribed</th>
                  <th scope="col" className={TH}>Currency</th>
                  <th scope="col" className={TH}>Status</th>
                  {writer ? <th scope="col" className={TH}><span className="sr-only">Actions</span></th> : null}
                </tr>
              </thead>
              <tbody>
                {rows.map((i) => (
                  <tr key={i.id} className="border-b last:border-0">
                    <td className={`${TD} font-medium`}>
                      <Link href={`/products/${i.productId}`} className="hover:underline">{i.productName}</Link>
                    </td>
                    <td className={`${TD} tabular-nums`}>{formatDate(i.startDate)}</td>
                    <td className={`${TD} tabular-nums`}>{formatDate(i.endDate)}</td>
                    <td className={`${TD} tabular-nums`}>{formatAmount(i.committedAmount)}</td>
                    <td className={`${TD} tabular-nums`}>{formatAmount(i.subscribedAmount)}</td>
                    <td className={`${TD} text-muted-foreground`}>{i.currency}</td>
                    <td className={TD}>
                      <Badge variant={i.status === "redeemed" ? "outline" : "default"} className="font-normal">
                        {label(INVESTMENT_STATUS_LABEL, i.status)}
                      </Badge>
                    </td>
                    {writer ? (
                      <td className={TD}>
                        <Button size="sm" variant="ghost" onClick={() => setEditing(i)}
                          aria-label={`Edit investment in ${i.productName}`}>
                          <Pencil className="size-4" />
                        </Button>
                        <Button size="sm" variant="ghost" aria-label={`Delete investment in ${i.productName}`}
                          onClick={() => { setReason(""); setRemoveError(null); setRemoving(i); }}>
                          <Trash2 className="size-4" />
                        </Button>
                      </td>
                    ) : null}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <section aria-label="Fee terms" className="grid content-start gap-3">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold">Fee terms</h2>
          {writer ? (
            <Button size="sm" variant="outline" onClick={() => setAddingFees(true)} disabled={rows.length === 0}>
              <Plus className="size-4" />
              New terms
            </Button>
          ) : null}
        </div>
        <FeeTerms
          rows={fees.data?.data ?? []}
          loading={fees.isLoading}
          error={fees.isError}
          empty="No fee terms for this account's investments yet. The product's default terms apply."
          investmentName={(id) => names.get(id) ?? "—"}
        />
      </section>

      {writer ? (
        <>
          <InvestmentDialog open={adding} onOpenChange={setAdding} accountId={accountId} />
          <InvestmentDialog
            open={editing !== undefined}
            onOpenChange={(o) => { if (!o) setEditing(undefined); }}
            accountId={accountId}
            investment={editing}
          />
          <Dialog open={removing !== undefined} onOpenChange={(o) => { if (!o && !removeBusy) setRemoving(undefined); }}>
            <DialogContent className="gap-5 sm:max-w-md">
              <DialogHeader>
                <DialogTitle>Delete investment in {removing?.productName}</DialogTitle>
                <DialogDescription>
                  The investment leaves this account&apos;s list. The change stays in the audit log.
                </DialogDescription>
              </DialogHeader>
              <FormError message={removeError} />
              <FormField id="investment-delete-reason" label="Reason" autoComplete="off" value={reason}
                onChange={(e) => setReason(e.target.value)} />
              <DialogFooter>
                <Button variant="outline" onClick={() => setRemoving(undefined)} disabled={removeBusy}>Cancel</Button>
                <Button
                  disabled={removeBusy || reason.trim().length < 3}
                  onClick={async () => {
                    if (!removing) return;
                    setRemoveBusy(true);
                    setRemoveError(null);
                    try {
                      await productsDeleteInvestment(removing.id, { reason: reason.trim() }, {
                        headers: { "Content-Type": "application/json", "If-Match": String(removing.dataVersion) },
                      });
                      setRemoving(undefined);
                      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/accounts"] });
                      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/products"] });
                    } catch (e) {
                      setRemoveError(toApiError(e).message);
                    } finally {
                      setRemoveBusy(false);
                    }
                  }}
                >
                  {removeBusy ? "Deleting…" : "Delete"}
                </Button>
              </DialogFooter>
            </DialogContent>
          </Dialog>
          <FeeDialog
            open={addingFees}
            onOpenChange={setAddingFees}
            title="New fee terms for an investment"
            investments={rows.map((i) => ({ id: i.id, name: names.get(i.id) ?? i.productName }))}
            save={(body, investmentId) => productsAddAccountFees(accountId, { ...body, investmentId })}
            onSaved={() =>
              void queryClient.invalidateQueries({ queryKey: getProductsListAccountFeesQueryKey(accountId) })
            }
          />
        </>
      ) : null}
    </>
  );
}
