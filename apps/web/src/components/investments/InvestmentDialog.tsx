"use client";

// Add or edit a client investment (PLAN.md M8): an account's investment in a product.
// Analyst and Admin. The product and the account do not change once saved.
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  getProductsListInvestmentsQueryKey,
  productsCreateInvestment,
  productsUpdateInvestment,
  useProductsListProducts,
} from "@/api/generated/intelbook";
import type {
  EnvelopeInvestmentOut,
  InvestmentCreateBody,
  InvestmentOut,
  InvestmentUpdateBody,
} from "@/api/generated/model";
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
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { INVESTMENT_STATUS_LABEL } from "@/lib/products";
import { toApiError } from "@/services/api";

const amount = z
  .string()
  .trim()
  .refine((v) => v === "" || /^\d{1,16}(\.\d{1,4})?$/.test(v), "An amount such as 1000000 or 2500000.50.");

const schema = z
  .object({
    productId: z.string().min(1, "Choose the product."),
    startDate: z.string().min(1, "Enter the start date."),
    endDate: z.string(),
    committedAmount: amount,
    subscribedAmount: amount,
    currency: z
      .string()
      .transform((v) => v.trim().toUpperCase())
      .refine((v) => /^[A-Z]{3}$/.test(v), "A 3-letter code such as INR or USD."),
    status: z.string(),
  })
  .superRefine((v, ctx) => {
    if (v.endDate && v.startDate && v.endDate < v.startDate) {
      ctx.addIssue({ code: "custom", path: ["endDate"], message: "The end date cannot be before the start date." });
    }
  });
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

/** "1000000.5000" becomes "1000000.5": trailing zeros dropped, the digits kept as text. */
function plain(value: string | null | undefined): string {
  if (!value) return "";
  return value.includes(".") ? value.replace(/\.?0+$/, "") : value;
}

function defaults(inv?: InvestmentOut): Values {
  return {
    productId: inv?.productId ?? "",
    startDate: inv?.startDate ?? "",
    endDate: inv?.endDate ?? "",
    committedAmount: plain(inv?.committedAmount),
    subscribedAmount: plain(inv?.subscribedAmount),
    currency: inv?.currency ?? "INR",
    status: inv?.status ?? "active",
  };
}

const orNull = (v: string) => (v.trim() ? v.trim() : null);

export function toInvestmentCreateBody(v: Clean): InvestmentCreateBody {
  return {
    productId: v.productId,
    startDate: v.startDate,
    endDate: v.endDate || null,
    committedAmount: orNull(v.committedAmount),
    subscribedAmount: orNull(v.subscribedAmount),
    currency: v.currency,
    status: v.status as InvestmentCreateBody["status"],
  };
}

/** Every field but the product, which the API does not change. */
export function toInvestmentUpdateBody(v: Clean): InvestmentUpdateBody {
  const { productId: _product, ...rest } = toInvestmentCreateBody(v);
  void _product;
  return rest;
}

export function InvestmentDialog({
  open,
  onOpenChange,
  accountId,
  investment,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  accountId: string;
  /** Given to edit this investment; left out to add one. */
  investment?: InvestmentOut;
}) {
  const queryClient = useQueryClient();
  const editing = Boolean(investment);
  const products = useProductsListProducts({ query: { enabled: open } });
  const form = useForm<Values, unknown, Clean>({
    resolver: zodResolver(schema),
    defaultValues: defaults(investment),
  });
  const { reset } = form;
  const latest = useRef(investment);
  latest.current = investment;
  useEffect(() => {
    if (open) reset(defaults(latest.current));
  }, [open, reset]);
  const { errors } = form.formState;

  const save = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean): Promise<EnvelopeInvestmentOut> =>
      investment
        ? productsUpdateInvestment(investment.id, toInvestmentUpdateBody(v), {
            headers: { "Content-Type": "application/json", "If-Match": String(investment.dataVersion) },
          })
        : productsCreateInvestment(accountId, toInvestmentCreateBody(v)),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: getProductsListInvestmentsQueryKey(accountId) });
      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/products"] }); // use counts
    },
  });

  const close = (next: boolean) => {
    if (!next && save.isPending) return;
    if (!next) {
      form.reset(defaults(investment));
      save.reset();
    }
    onOpenChange(next);
  };

  const submit = form.handleSubmit((values) =>
    save.mutate(values, {
      onSuccess: (r) => {
        toast.success(r.message);
        form.reset(defaults(r.data));
        save.reset();
        onOpenChange(false);
      },
    }),
  );

  const select = (
    name: "productId" | "status",
    id: string,
    text: string,
    options: [string, string][],
    disabled?: boolean,
    error?: string,
  ) => (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{text}</Label>
      <Controller
        control={form.control}
        name={name}
        render={({ field }) => (
          <Select value={field.value || undefined} onValueChange={field.onChange} disabled={disabled}>
            <SelectTrigger id={id} className="w-full" aria-invalid={error ? true : undefined}>
              <SelectValue placeholder="Choose" />
            </SelectTrigger>
            <SelectContent>
              {options.map(([key, text2]) => (
                <SelectItem key={key} value={key}>{text2}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      />
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
    </div>
  );

  // A closed product stays in the list when editing an investment that already uses it.
  const productOptions: [string, string][] = (products.data?.data ?? [])
    .filter((p) => p.status === "active" || p.id === investment?.productId)
    .map((p) => [p.id, p.name]);
  const apiError = save.isError ? toApiError(save.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit investment in ${investment?.productName}` : "Add investment"}</DialogTitle>
          <DialogDescription>This account&apos;s investment in one product, with its amounts and dates.</DialogDescription>
        </DialogHeader>
        <form id="investment-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
            {select("productId", "investment-product", "Product", productOptions, editing, errors.productId?.message)}
            {select("status", "investment-status", "Status", Object.entries(INVESTMENT_STATUS_LABEL))}
            <FormField id="investment-start" label="Start date" type="date" error={errors.startDate?.message}
              {...form.register("startDate")} />
            <FormField id="investment-end" label="End date (optional)" type="date" error={errors.endDate?.message}
              {...form.register("endDate")} />
            <FormField id="investment-committed" label="Committed amount (optional)" inputMode="decimal"
              autoComplete="off" error={errors.committedAmount?.message} {...form.register("committedAmount")} />
            <FormField id="investment-subscribed" label="Subscribed amount (optional)" inputMode="decimal"
              autoComplete="off" error={errors.subscribedAmount?.message} {...form.register("subscribedAmount")} />
            <FormField id="investment-currency" label="Currency" autoComplete="off" maxLength={3} placeholder="INR"
              error={errors.currency?.message} {...form.register("currency")} />
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="investment-form" disabled={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add investment"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
