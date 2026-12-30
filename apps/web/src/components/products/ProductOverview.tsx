"use client";

// Product page: the product's details and its default fee terms with their history
// (PLAN.md M8). Admin edits the product and adds fee terms.
import { ArrowLeft, Pencil, Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import {
  getProductsListProductFeesQueryKey,
  productsAddProductFees,
  useProductsGetProduct,
  useProductsListProductFees,
} from "@/api/generated/intelbook";
import { FeeDialog } from "@/components/fees/FeeDialog";
import { FeeTerms } from "@/components/fees/FeeTerms";
import { ProductDialog } from "@/components/products/ProductDialog";
import { ProductNavs } from "@/components/products/ProductNavs";
import { ProductPerformance } from "@/components/products/ProductPerformance";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { formatDate, formatDateTime } from "@/lib/format";
import { BUSINESS_LINE_LABEL, PRODUCT_STATUS_LABEL, PRODUCT_TYPE_LABEL } from "@/lib/products";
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

export function ProductOverview({ productId }: { productId: string }) {
  const { can } = usePermissions();
  const queryClient = useQueryClient();
  const query = useProductsGetProduct(productId, { query: { meta: { silent: true } } });
  const fees = useProductsListProductFees(productId, { query: { meta: { silent: true } } });
  const [editing, setEditing] = useState(false);
  const [addingFees, setAddingFees] = useState(false);

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading product…</p>;
  }
  const p = query.data?.data;
  if (query.isError || !p) {
    const notFound = !query.isError || [404, 422].includes(toApiError(query.error).status);
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">{notFound ? "Product not found" : "Product could not be loaded"}</h1>
        <p className="text-sm text-muted-foreground">{notFound ? "It may have been deleted." : "Try again in a moment."}</p>
        <Link href="/products" className="text-sm underline">Back to products</Link>
      </div>
    );
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href="/products" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          Products
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-2xl font-semibold">{p.name}</h1>
            <span className="text-muted-foreground">{label(BUSINESS_LINE_LABEL, p.businessLine)}</span>
            <Badge variant={p.status === "active" ? "default" : "outline"} className="font-normal">
              {label(PRODUCT_STATUS_LABEL, p.status)}
            </Badge>
          </div>
          {can("manage_users") ? (
            <Button variant="outline" onClick={() => setEditing(true)}>
              <Pencil className="size-4" />
              Edit product
            </Button>
          ) : null}
        </div>
      </div>

      <section aria-label="Product details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="Type">{label(PRODUCT_TYPE_LABEL, p.productType)}</Detail>
          <Detail term="Manager">{p.manager ?? "—"}</Detail>
          <Detail term="Currency">{p.currency}</Detail>
          <Detail term="Inception">{formatDate(p.inceptionDate)}</Detail>
          <Detail term="Accounts">{p.accountCount}</Detail>
          <Detail term="Client investments">{p.investmentCount}</Detail>
          <Detail term="Created">{formatDateTime(p.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(p.updatedAt ?? p.createdAt)}</Detail>
          <Detail term="Mandate" className="col-span-2 md:col-span-4">{p.mandate ?? "—"}</Detail>
        </dl>
      </section>

      <ProductPerformance productId={p.id} canEdit={can("manage_users")} />
      <ProductNavs productId={p.id} currency={p.currency} canEdit={can("edit_in_portal")} />

      <section className="grid gap-2" aria-label="Default fee terms">
        <div className="flex items-center justify-between gap-3">
          <h2 className="text-base font-semibold">Default fee terms</h2>
          {can("manage_users") ? (
            <Button size="sm" variant="outline" onClick={() => setAddingFees(true)}>
              <Plus className="size-4" />
              New terms
            </Button>
          ) : null}
        </div>
        <FeeTerms
          rows={fees.data?.data ?? []}
          loading={fees.isLoading}
          error={fees.isError}
          empty="No default fee terms yet. They apply to a client investment that has no terms of its own."
        />
      </section>

      {can("manage_users") ? (
        <>
          <ProductDialog open={editing} onOpenChange={setEditing} product={p} />
          <FeeDialog
            open={addingFees}
            onOpenChange={setAddingFees}
            title={`New default fee terms for ${p.name}`}
            save={(body) => productsAddProductFees(p.id, body)}
            onSaved={() =>
              void queryClient.invalidateQueries({ queryKey: getProductsListProductFeesQueryKey(p.id) })
            }
          />
        </>
      ) : null}
    </div>
  );
}
