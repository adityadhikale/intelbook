"use client";

// Add or edit an instrument (PLAN.md M6). Admin only. Moving an instrument to Active verifies it.
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  getInstrumentsGetInstrumentQueryKey,
  instrumentsCreateInstrument,
  instrumentsUpdateInstrument,
} from "@/api/generated/intelbook";
import type {
  EnvelopeInstrumentDetailOut,
  InstrumentCreateBody,
  InstrumentDetailOut,
  InstrumentUpdateBody,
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
import {
  ASSET_CLASS_LABEL,
  INSTRUMENT_STATUS_LABEL,
  ISIN_PATTERN,
  OPTION_LABEL,
  PLAN_LABEL,
} from "@/lib/instruments";
import { refreshViewsAndConcentration } from "@/lib/refresh";
import { toApiError } from "@/services/api";

const NONE = "none";
const text = (max = 300) => z.string().max(max, `Keep this under ${max} characters.`);

const schema = z.object({
  name: z.string().trim().min(1, "Enter the name.").max(300, "Keep this under 300 characters."),
  isin: z.string().trim().refine((v) => v === "" || ISIN_PATTERN.test(v), "12 characters, e.g. INE000A01010."),
  assetClass: z.string().min(1, "Choose the asset class."),
  status: z.string(),
  shortName: text(),
  subClass: text(),
  nseSymbol: text(50),
  bseCode: text(50),
  amfiCode: text(50),
  ticker: text(50),
  exchange: text(50),
  country: z
    .string()
    .transform((v) => v.trim().toUpperCase())
    .refine((v) => /^[A-Z]{2}$/.test(v), "A 2-letter code such as IN or US."),
  currency: z
    .string()
    .transform((v) => v.trim().toUpperCase())
    .refine((v) => /^[A-Z]{3}$/.test(v), "A 3-letter code such as INR or USD."),
  sector: text(),
  crestSector: text(),
  mfCategory: text(),
  fundHouse: text(),
  plan: z.string(),
  option: z.string(),
  expenseRatio: z
    .string()
    .trim()
    .refine((v) => v === "" || (/^\d{1,3}(\.\d{1,6})?$/.test(v) && Number(v) < 1000), "A number such as 0.75."),
});
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

function defaults(i?: InstrumentDetailOut): Values {
  return {
    name: i?.name ?? "",
    isin: i?.isin ?? "",
    assetClass: i?.assetClass ?? "equity",
    status: i?.status ?? "active",
    shortName: i?.shortName ?? "",
    subClass: i?.subClass ?? "",
    nseSymbol: i?.nseSymbol ?? "",
    bseCode: i?.bseCode ?? "",
    amfiCode: i?.amfiCode ?? "",
    ticker: i?.ticker ?? "",
    exchange: i?.exchange ?? "",
    country: i?.country ?? "IN",
    currency: i?.currency ?? "INR",
    sector: i?.sector ?? "",
    crestSector: i?.crestSector ?? "",
    mfCategory: i?.mfCategory ?? "",
    fundHouse: i?.fundHouse ?? "",
    plan: i?.plan ?? NONE,
    option: i?.option ?? NONE,
    expenseRatio: i?.expenseRatio ? String(Number(i.expenseRatio)) : "",
  };
}

const orNull = (v: string) => (v.trim() ? v.trim() : null);

export function toInstrumentBody(v: Clean): InstrumentCreateBody & InstrumentUpdateBody {
  return {
    name: v.name,
    isin: orNull(v.isin),
    assetClass: v.assetClass as InstrumentCreateBody["assetClass"],
    status: v.status as InstrumentCreateBody["status"],
    shortName: orNull(v.shortName),
    subClass: orNull(v.subClass),
    nseSymbol: orNull(v.nseSymbol),
    bseCode: orNull(v.bseCode),
    amfiCode: orNull(v.amfiCode),
    ticker: orNull(v.ticker),
    exchange: orNull(v.exchange),
    country: v.country,
    currency: v.currency,
    sector: orNull(v.sector),
    crestSector: orNull(v.crestSector),
    mfCategory: orNull(v.mfCategory),
    fundHouse: orNull(v.fundHouse),
    plan: v.plan === NONE ? null : (v.plan as InstrumentCreateBody["plan"]),
    option: v.option === NONE ? null : (v.option as InstrumentCreateBody["option"]),
    expenseRatio: orNull(v.expenseRatio),
  };
}

export function InstrumentDialog({
  open,
  onOpenChange,
  instrument,
  onSaved,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Given to edit this instrument; left out to add one. */
  instrument?: InstrumentDetailOut;
  /** Called with the saved instrument (a new one is opened by the list). */
  onSaved?: (saved: InstrumentDetailOut) => void;
}) {
  const queryClient = useQueryClient();
  const editing = Boolean(instrument);
  const form = useForm<Values, unknown, Clean>({ resolver: zodResolver(schema), defaultValues: defaults(instrument) });
  const { reset } = form;
  const latest = useRef(instrument);
  latest.current = instrument;
  useEffect(() => {
    if (open) reset(defaults(latest.current));
  }, [open, reset]);
  const { errors } = form.formState;

  const save = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean): Promise<EnvelopeInstrumentDetailOut> =>
      instrument
        ? instrumentsUpdateInstrument(instrument.id, toInstrumentBody(v), {
            headers: { "Content-Type": "application/json", "If-Match": String(instrument.dataVersion) },
          })
        : instrumentsCreateInstrument(toInstrumentBody(v) as InstrumentCreateBody),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/instruments"] });
      void queryClient.invalidateQueries({ queryKey: getInstrumentsGetInstrumentQueryKey(r.data.id) });
      void refreshViewsAndConcentration(queryClient);
    },
  });

  const close = (next: boolean) => {
    if (!next && save.isPending) return;
    if (!next) {
      form.reset(defaults(instrument));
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
        onSaved?.(r.data);
      },
    }),
  );

  const select = (
    name: "assetClass" | "status" | "plan" | "option",
    id: string,
    label: string,
    options: [string, string][],
    error?: string,
  ) => (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <Controller
        control={form.control}
        name={name}
        render={({ field }) => (
          <Select value={field.value || undefined} onValueChange={field.onChange}>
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

  const field = (id: string, label: string, name: keyof Values, extra: Record<string, unknown> = {}) => (
    <FormField id={id} label={label} autoComplete="off" error={errors[name]?.message as string | undefined}
      {...form.register(name)} {...extra} />
  );

  const apiError = save.isError ? toApiError(save.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="max-h-[90vh] gap-5 overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit ${instrument?.name}` : "Add instrument"}</DialogTitle>
          <DialogDescription>
            A share, fund scheme, ETF, bond or other security. The ISIN identifies it where there is one.
          </DialogDescription>
        </DialogHeader>
        <form id="instrument-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
            <div className="sm:col-span-2">{field("instrument-name", "Name", "name")}</div>
            {field("instrument-isin", "ISIN (optional)", "isin", { maxLength: 12, placeholder: "INE000A01010" })}
            {select("assetClass", "instrument-class", "Asset class", Object.entries(ASSET_CLASS_LABEL), errors.assetClass?.message)}
            {select("status", "instrument-status", "Status", Object.entries(INSTRUMENT_STATUS_LABEL).filter(([k]) => k !== "merged"))}
            {field("instrument-short", "Short name (optional)", "shortName")}
            {field("instrument-nse", "NSE symbol (optional)", "nseSymbol")}
            {field("instrument-bse", "BSE code (optional)", "bseCode")}
            {field("instrument-amfi", "AMFI code (optional)", "amfiCode")}
            {field("instrument-ticker", "Ticker (optional)", "ticker")}
            {field("instrument-exchange", "Exchange (optional)", "exchange")}
            {field("instrument-sub", "Sub-class (optional)", "subClass")}
            {field("instrument-country", "Country", "country", { maxLength: 2 })}
            {field("instrument-currency", "Currency", "currency", { maxLength: 3 })}
            {field("instrument-sector", "Sector (optional)", "sector")}
            {field("instrument-crest-sector", "CREST sector (optional)", "crestSector")}
            {field("instrument-mf-category", "Fund category (optional)", "mfCategory")}
            {field("instrument-fund-house", "Fund house (optional)", "fundHouse")}
            {select("plan", "instrument-plan", "Plan", [[NONE, "Not set"], ...Object.entries(PLAN_LABEL)])}
            {select("option", "instrument-option", "Option", [[NONE, "Not set"], ...Object.entries(OPTION_LABEL)])}
            {field("instrument-expense", "Expense ratio % (optional)", "expenseRatio", { inputMode: "decimal" })}
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="instrument-form" disabled={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add instrument"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
