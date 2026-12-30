"use client";

// A product's NAV history (PLAN.md §15 screen 13). Analyst and Admin enter it; entering a day
// again replaces its figure.
import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { useState, type FormEvent } from "react";

import {
  getProductsListNavsQueryKey,
  useProductsListNavs,
  useProductsSaveNav,
} from "@/api/generated/intelbook";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { formatDate, formatNumber } from "@/lib/format";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-1.5 text-sm whitespace-nowrap";
const SHOWN = 6;

function NavDialog({ productId, onClose }: { productId: string; onClose: () => void }) {
  const queryClient = useQueryClient();
  const save = useProductsSaveNav({ mutation: { meta: { silent: true } } });
  const [navDate, setNavDate] = useState("");
  const [nav, setNav] = useState("");
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    setError(null);
    if (!navDate) return setError("Enter the date of the NAV.");
    if (!(Number(nav) > 0)) return setError("Enter a NAV above zero.");
    try {
      await save.mutateAsync({ productId, data: { navDate, nav: nav.trim() } });
      await queryClient.invalidateQueries({ queryKey: getProductsListNavsQueryKey(productId) });
      onClose();
    } catch (e) {
      setError(toApiError(e).message);
    }
  };

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add NAV</DialogTitle>
          <DialogDescription>A date that already has a NAV gets the new figure.</DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="grid gap-3" noValidate>
          <div className="grid gap-1">
            <Label htmlFor="navDate">Date</Label>
            <Input id="navDate" type="date" value={navDate} onChange={(e) => setNavDate(e.target.value)} />
          </div>
          <div className="grid gap-1">
            <Label htmlFor="nav">NAV per unit</Label>
            <Input id="nav" type="number" min="0" step="0.00000001" value={nav} onChange={(e) => setNav(e.target.value)} />
          </div>
          {error ? <p className="text-sm text-destructive" role="alert">{error}</p> : null}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>Cancel</Button>
            <Button type="submit" disabled={save.isPending}>Save NAV</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ProductNavs({ productId, currency, canEdit }: {
  productId: string;
  currency: string;
  canEdit: boolean;
}) {
  const query = useProductsListNavs(productId, { query: { meta: { silent: true } } });
  const [adding, setAdding] = useState(false);
  const [all, setAll] = useState(false);
  const navs = query.data?.data ?? [];
  const latest = navs[0];
  return (
    <section aria-label="NAV history" className="grid gap-2">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          NAV history
          {latest ? (
            <span className="ml-2 font-normal text-muted-foreground">
              {currency} {formatNumber(Number(latest.nav), 4)} on {formatDate(latest.navDate)}
            </span>
          ) : null}
        </h2>
        {canEdit ? (
          <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
            <Plus className="size-4" />
            Add NAV
          </Button>
        ) : null}
      </div>
      {navs.length === 0 ? (
        <p className="rounded-lg border border-dashed p-4 text-sm text-muted-foreground">
          {query.isLoading ? "Loading NAVs…" : query.isError ? "NAVs could not be loaded." : "No NAV entered yet."}
        </p>
      ) : (
        <div className="max-w-md overflow-x-auto rounded-lg border" tabIndex={0}>
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th className={TH}>Date</th>
                <th className={`${TH} text-right`}>NAV</th>
              </tr>
            </thead>
            <tbody>
              {(all ? navs : navs.slice(0, SHOWN)).map((row) => (
                <tr key={row.navDate} className="border-b last:border-0">
                  <td className={TD}>{formatDate(row.navDate)}</td>
                  <td className={`${TD} text-right tabular-nums`}>{formatNumber(Number(row.nav), 4)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {navs.length > SHOWN ? (
        <button type="button" className="w-fit text-xs underline" onClick={() => setAll(!all)}>
          {all ? "Show fewer" : `Show all ${navs.length}`}
        </button>
      ) : null}
      {adding ? <NavDialog productId={productId} onClose={() => setAdding(false)} /> : null}
    </section>
  );
}
