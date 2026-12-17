"use client";

// Products (PLAN.md §15 screen 8): every product with its business line, type and use. Every
// role reads; an Admin adds products. A product opens its own page with its default fee terms.
import { Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { useProductsListProducts } from "@/api/generated/intelbook";
import { ProductDialog } from "@/components/products/ProductDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { BUSINESS_LINE_LABEL, PRODUCT_STATUS_LABEL, PRODUCT_TYPE_LABEL } from "@/lib/products";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function ProductsList() {
  const { can } = usePermissions();
  const [adding, setAdding] = useState(false);
  const query = useProductsListProducts();
  const rows = query.data?.data ?? [];

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-semibold">Products</h1>
        {can("manage_users") ? (
          <Button onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add product
          </Button>
        ) : null}
      </div>
      {query.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading products…</p>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">Products could not be loaded.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Product</th>
                <th scope="col" className={TH}>Business line</th>
                <th scope="col" className={TH}>Type</th>
                <th scope="col" className={TH}>Manager</th>
                <th scope="col" className={TH}>Currency</th>
                <th scope="col" className={TH}>Accounts</th>
                <th scope="col" className={TH}>Investments</th>
                <th scope="col" className={TH}>Status</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((p) => (
                <tr key={p.id} className="border-b last:border-0">
                  <td className={`${TD} font-medium`}>
                    <Link href={`/products/${p.id}`} className="hover:underline">{p.name}</Link>
                  </td>
                  <td className={TD}>{label(BUSINESS_LINE_LABEL, p.businessLine)}</td>
                  <td className={TD}>{label(PRODUCT_TYPE_LABEL, p.productType)}</td>
                  <td className={`${TD} text-muted-foreground`}>{p.manager ?? "—"}</td>
                  <td className={`${TD} text-muted-foreground`}>{p.currency}</td>
                  <td className={`${TD} tabular-nums`}>{p.accountCount}</td>
                  <td className={`${TD} tabular-nums`}>{p.investmentCount}</td>
                  <td className={TD}>
                    <Badge variant={p.status === "active" ? "default" : "outline"} className="font-normal">
                      {label(PRODUCT_STATUS_LABEL, p.status)}
                    </Badge>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {can("manage_users") ? <ProductDialog open={adding} onOpenChange={setAdding} /> : null}
    </div>
  );
}
