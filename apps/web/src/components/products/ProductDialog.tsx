"use client";

// Add or edit a product (PLAN.md M8). Admin only.
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  getProductsGetProductQueryKey,
  getProductsListProductsQueryKey,
  productsCreateProduct,
  productsUpdateProduct,
} from "@/api/generated/intelbook";
import type {
  EnvelopeProductOut,
  ProductCreateBody,
  ProductOut,
  ProductUpdateBody,
} from "@/api/generated/model";
import { todayInIndia } from "@/components/clients/NewClientDialog";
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
import { BUSINESS_LINE_LABEL, PRODUCT_STATUS_LABEL, PRODUCT_TYPE_LABEL } from "@/lib/products";
import { toApiError } from "@/services/api";

const schema = z.object({
  name: z.string().trim().min(1, "Enter the product name.").max(200, "Keep this under 200 characters."),
  businessLine: z.string().min(1, "Choose the business line."),
  productType: z.string().min(1, "Choose the product type."),
  manager: z.string().max(200, "Keep this under 200 characters."),
  mandate: z.string().max(2000, "Keep this under 2,000 characters."),
  currency: z
    .string()
    .transform((v) => v.trim().toUpperCase())
    .refine((v) => /^[A-Z]{3}$/.test(v), "A 3-letter code such as INR or USD."),
  inceptionDate: z.string(),
  status: z.string(),
});
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

function defaults(product?: ProductOut): Values {
  return {
    name: product?.name ?? "",
    businessLine: product?.businessLine ?? "pms",
    productType: product?.productType ?? "pms",
    manager: product?.manager ?? "",
    mandate: product?.mandate ?? "",
    currency: product?.currency ?? "INR",
    inceptionDate: product?.inceptionDate ?? "",
    status: product?.status ?? "active",
  };
}

const orNull = (v: string) => (v.trim() ? v.trim() : null);

export function toProductBody(v: Clean): ProductCreateBody & ProductUpdateBody {
  return {
    name: v.name,
    businessLine: v.businessLine as ProductCreateBody["businessLine"],
    productType: v.productType as ProductCreateBody["productType"],
    manager: orNull(v.manager),
    mandate: orNull(v.mandate),
    currency: v.currency,
    inceptionDate: v.inceptionDate || null,
    status: v.status as ProductCreateBody["status"],
  };
}

export function ProductDialog({
  open,
  onOpenChange,
  product,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Given to edit this product; left out to add one. */
  product?: ProductOut;
}) {
  const queryClient = useQueryClient();
  const editing = Boolean(product);
  const form = useForm<Values, unknown, Clean>({ resolver: zodResolver(schema), defaultValues: defaults(product) });
  const { reset } = form;
  // Start from the product as it is when the dialog opens; a refetch while open must not wipe typing.
  const latest = useRef(product);
  latest.current = product;
  useEffect(() => {
    if (open) reset(defaults(latest.current));
  }, [open, reset]);
  const { errors } = form.formState;

  const save = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean): Promise<EnvelopeProductOut> =>
      product
        ? productsUpdateProduct(product.id, toProductBody(v), {
            headers: { "Content-Type": "application/json", "If-Match": String(product.dataVersion) },
          })
        : productsCreateProduct(toProductBody(v) as ProductCreateBody),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: getProductsListProductsQueryKey() });
      void queryClient.invalidateQueries({ queryKey: getProductsGetProductQueryKey(r.data.id) });
    },
  });

  const close = (next: boolean) => {
    if (!next && save.isPending) return;
    if (!next) {
      form.reset(defaults(product));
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
    name: "businessLine" | "productType" | "status",
    id: string,
    text: string,
    options: Record<string, string>,
    error?: string,
  ) => (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{text}</Label>
      <Controller
        control={form.control}
        name={name}
        render={({ field }) => (
          <Select value={field.value || undefined} onValueChange={field.onChange}>
            <SelectTrigger id={id} className="w-full" aria-invalid={error ? true : undefined}>
              <SelectValue placeholder="Choose" />
            </SelectTrigger>
            <SelectContent>
              {Object.entries(options).map(([key, text2]) => (
                <SelectItem key={key} value={key}>{text2}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      />
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
    </div>
  );

  const apiError = save.isError ? toApiError(save.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit ${product?.name}` : "Add product"}</DialogTitle>
          <DialogDescription>A product CREST advises on or manages, or an outside fund clients hold.</DialogDescription>
        </DialogHeader>
        <form id="product-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-2">
            <FormField id="product-name" label="Product name" autoComplete="off" error={errors.name?.message}
              {...form.register("name")} />
            <FormField id="product-manager" label="Manager (optional)" autoComplete="off"
              error={errors.manager?.message} {...form.register("manager")} />
            {select("businessLine", "product-line", "Business line", BUSINESS_LINE_LABEL, errors.businessLine?.message)}
            {select("productType", "product-type", "Product type", PRODUCT_TYPE_LABEL, errors.productType?.message)}
            <FormField id="product-currency" label="Currency" autoComplete="off" maxLength={3} placeholder="INR"
              error={errors.currency?.message} {...form.register("currency")} />
            <FormField id="product-inception" label="Inception date (optional)" type="date" max={todayInIndia()}
              error={errors.inceptionDate?.message} {...form.register("inceptionDate")} />
            {select("status", "product-status", "Status", PRODUCT_STATUS_LABEL)}
          </div>
          <FormField id="product-mandate" label="Mandate (optional)" autoComplete="off" error={errors.mandate?.message}
            {...form.register("mandate")} />
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="product-form" disabled={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add product"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
