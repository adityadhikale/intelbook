"use client";

// New fee terms effective from a date (PLAN.md M8). The terms before it close on that date.
// Used for a product's default terms (Admin) and for a client investment's terms (Analyst, Admin).
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import type { FeeBody, FeeBodyCrystallisation, FeeBodyFeeParty } from "@/api/generated/model";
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
import { CRYSTALLISATION_LABEL, FEE_PARTY_LABEL } from "@/lib/products";
import { toApiError } from "@/services/api";

const NONE = "none";
const pct = z
  .string()
  .trim()
  .refine((v) => v === "" || (/^\d{1,3}(\.\d{1,4})?$/.test(v) && Number(v) <= 100), "A percentage from 0 to 100.");

const schema = z
  .object({
    investmentId: z.string(),
    feeParty: z.string().min(1),
    operationFeePct: pct,
    managementFeePct: pct,
    performanceFeePct: pct,
    hurdlePct: pct,
    highWaterMark: z.string(),
    catchUp: z.string(),
    crystallisation: z.string(),
    effectiveFrom: z.string().min(1, "Enter the date these terms start."),
    notes: z.string().max(2000, "Keep notes under 2,000 characters."),
  })
  .superRefine((v, ctx) => {
    if (!v.operationFeePct && !v.managementFeePct && !v.performanceFeePct && !v.hurdlePct) {
      ctx.addIssue({ code: "custom", path: ["managementFeePct"], message: "Enter at least one fee percentage." });
    }
  });
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

const blank = (investmentId: string): Values => ({
  investmentId,
  feeParty: "product_manager",
  operationFeePct: "",
  managementFeePct: "",
  performanceFeePct: "",
  hurdlePct: "",
  highWaterMark: "false",
  catchUp: "false",
  crystallisation: NONE,
  effectiveFrom: todayInIndia(),
  notes: "",
});

const num = (v: string) => (v.trim() ? v.trim() : null);

export function toFeeBody(v: Clean): FeeBody {
  return {
    feeParty: v.feeParty as FeeBodyFeeParty,
    operationFeePct: num(v.operationFeePct),
    managementFeePct: num(v.managementFeePct),
    performanceFeePct: num(v.performanceFeePct),
    hurdlePct: num(v.hurdlePct),
    highWaterMark: v.highWaterMark === "true",
    catchUp: v.catchUp === "true",
    crystallisation: v.crystallisation === NONE ? null : (v.crystallisation as FeeBodyCrystallisation),
    effectiveFrom: v.effectiveFrom,
    notes: num(v.notes),
  } as FeeBody;
}

export function FeeDialog({
  open,
  onOpenChange,
  title,
  investments,
  save,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  /** Given on an account's page: the investment the terms are for. Left out for a product. */
  investments?: { id: string; name: string }[];
  save: (body: FeeBody, investmentId: string) => Promise<{ message: string }>;
  onSaved: () => void;
}) {
  const form = useForm<Values, unknown, Clean>({
    resolver: zodResolver(schema),
    defaultValues: blank(investments?.[0]?.id ?? ""),
  });
  const { reset } = form;
  const firstInvestment = investments?.[0]?.id ?? "";
  // Reset when the dialog opens only: a refetch while it is open must not wipe what was typed.
  const first = useRef(firstInvestment);
  first.current = firstInvestment;
  useEffect(() => {
    if (open) reset(blank(first.current));
  }, [open, reset]);
  const { errors } = form.formState;

  const mutation = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean) => save(toFeeBody(v), v.investmentId),
    onSuccess: onSaved,
  });

  const close = (next: boolean) => {
    if (!next && mutation.isPending) return;
    if (!next) {
      form.reset(blank(firstInvestment));
      mutation.reset();
    }
    onOpenChange(next);
  };

  const submit = form.handleSubmit((values) =>
    mutation.mutate(values, {
      onSuccess: (r) => {
        toast.success(r.message);
        mutation.reset();
        onOpenChange(false);
      },
    }),
  );

  const select = (
    name: "investmentId" | "feeParty" | "highWaterMark" | "catchUp" | "crystallisation",
    id: string,
    text: string,
    options: [string, string][],
  ) => (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{text}</Label>
      <Controller
        control={form.control}
        name={name}
        render={({ field }) => (
          <Select value={field.value || undefined} onValueChange={field.onChange}>
            <SelectTrigger id={id} className="w-full">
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
    </div>
  );

  const apiError = mutation.isError ? toApiError(mutation.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            The terms apply from the date you enter. The terms that applied before close on that date.
          </DialogDescription>
        </DialogHeader>
        <form id="fee-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
            {investments
              ? select("investmentId", "fee-investment", "Investment", investments.map((i) => [i.id, i.name]))
              : null}
            {select("feeParty", "fee-party", "Fee party", Object.entries(FEE_PARTY_LABEL))}
            <FormField id="fee-from" label="Effective from" type="date" error={errors.effectiveFrom?.message}
              {...form.register("effectiveFrom")} />
            <FormField id="fee-operation" label="Operation fee % (optional)" inputMode="decimal" autoComplete="off"
              error={errors.operationFeePct?.message} {...form.register("operationFeePct")} />
            <FormField id="fee-management" label="Management fee % (optional)" inputMode="decimal" autoComplete="off"
              error={errors.managementFeePct?.message} {...form.register("managementFeePct")} />
            <FormField id="fee-performance" label="Performance fee % (optional)" inputMode="decimal" autoComplete="off"
              error={errors.performanceFeePct?.message} {...form.register("performanceFeePct")} />
            <FormField id="fee-hurdle" label="Hurdle % (optional)" inputMode="decimal" autoComplete="off"
              error={errors.hurdlePct?.message} {...form.register("hurdlePct")} />
            {select("highWaterMark", "fee-hwm", "High-water mark", [["false", "No"], ["true", "Yes"]])}
            {select("catchUp", "fee-catchup", "Catch-up", [["false", "No"], ["true", "Yes"]])}
            {select("crystallisation", "fee-crystal", "Crystallisation", [
              [NONE, "Not set"],
              ...Object.entries(CRYSTALLISATION_LABEL),
            ])}
          </div>
          <FormField id="fee-notes" label="Notes (optional)" autoComplete="off" error={errors.notes?.message}
            {...form.register("notes")} />
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={mutation.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="fee-form" disabled={mutation.isPending}>
            {mutation.isPending ? "Saving…" : "Save terms"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
