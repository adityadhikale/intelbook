"use client";

// Add or edit an account (PLAN.md M2, §9.3 Accounts sheet). Analyst and Admin. The Account Code
// is set when the account is added; only an Admin changes it later (not built yet).
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  accountsCreateAccount,
  accountsUpdateAccount,
  getAccountsGetAccountQueryKey,
  getAccountsListAccountsQueryKey,
  useHoldersListHolders,
  useProductsListProducts,
} from "@/api/generated/intelbook";
import type {
  AccountCreateBody,
  AccountOut,
  AccountUpdateBody,
  EnvelopeAccountOut,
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
import {
  ACCOUNT_CODE_PATTERN,
  ACCOUNT_STATUS_LABEL,
  ACCOUNT_TYPE_LABEL,
  SLEEVE_SUGGESTIONS,
} from "@/lib/accounts";
import { toApiError } from "@/services/api";

const NONE = "none";

const schema = z
  .object({
    accountCode: z
      .string()
      .transform((v) => v.trim().toUpperCase())
      .refine((v) => ACCOUNT_CODE_PATTERN.test(v), "2 to 20 letters, digits or hyphens, e.g. SHAH-DMT-ZER."),
    holderId: z.string().min(1, "Choose the holder."),
    productId: z.string(),
    accountType: z.string().min(1, "Choose the account type."),
    provider: z.string().trim().min(1, "Enter the provider, e.g. Zerodha.").max(200, "Keep this under 200 characters."),
    label: z.string().max(200, "Keep this under 200 characters."),
    externalRef: z.string().max(200, "Keep this under 200 characters."),
    depository: z.string(),
    dpId: z.string().max(200, "Keep this under 200 characters."),
    currency: z
      .string()
      .transform((v) => v.trim().toUpperCase())
      .refine((v) => /^[A-Z]{3}$/.test(v), "A 3-letter code such as INR or USD."),
    isAdvised: z.string(),
    sleeve: z.string().max(200, "Keep this under 200 characters."),
    status: z.string(),
    openedOn: z.string(),
    closedOn: z.string(),
    notes: z.string().max(2000, "Keep notes under 2,000 characters."),
  })
  .superRefine((v, ctx) => {
    if (v.accountType === "pms" && v.productId === NONE) {
      ctx.addIssue({ code: "custom", path: ["productId"], message: "Choose the PMS product." });
    }
    const today = todayInIndia();
    if (v.openedOn > today && v.openedOn) {
      ctx.addIssue({ code: "custom", path: ["openedOn"], message: "The opening date cannot be in the future." });
    }
    // The closing date only counts while the status is Closed (the field is off otherwise).
    if (v.status !== "closed") return;
    if (v.status === "closed" && !v.closedOn) {
      ctx.addIssue({ code: "custom", path: ["closedOn"], message: "A closed account needs a closing date." });
    }
    if (v.closedOn && v.closedOn > today) {
      ctx.addIssue({ code: "custom", path: ["closedOn"], message: "The closing date cannot be in the future." });
    }
    if (v.openedOn && v.closedOn && v.closedOn < v.openedOn) {
      ctx.addIssue({ code: "custom", path: ["closedOn"], message: "The closing date cannot be before the opening date." });
    }
  });
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

function defaults(account?: AccountOut, holderId?: string): Values {
  return {
    accountCode: account?.accountCode ?? "",
    holderId: account?.holderId ?? holderId ?? "",
    productId: account?.productId ?? NONE,
    accountType: account?.accountType ?? "demat",
    provider: account?.provider ?? "",
    label: account?.label ?? "",
    externalRef: account?.externalRef ?? "",
    depository: account?.depository ?? NONE,
    dpId: account?.dpId ?? "",
    currency: account?.currency ?? "INR",
    isAdvised: account ? String(account.isAdvised) : "true",
    sleeve: account?.sleeve ?? "",
    status: account?.status ?? "active",
    openedOn: account?.openedOn ?? "",
    closedOn: account?.closedOn ?? "",
    notes: account?.notes ?? "",
  };
}

const orNull = (v: string) => (v.trim() ? v.trim() : null);

export function toAccountCreateBody(v: Clean): AccountCreateBody {
  return {
    accountCode: v.accountCode,
    holderId: v.holderId,
    productId: v.productId === NONE ? null : v.productId,
    accountType: v.accountType as AccountCreateBody["accountType"],
    provider: v.provider,
    label: orNull(v.label),
    externalRef: orNull(v.externalRef),
    depository: v.depository === NONE ? null : (v.depository as AccountCreateBody["depository"]),
    dpId: orNull(v.dpId),
    currency: v.currency,
    isAdvised: v.isAdvised === "true",
    sleeve: orNull(v.sleeve),
    status: v.status as AccountCreateBody["status"],
    openedOn: v.openedOn || null,
    closedOn: v.status === "closed" ? v.closedOn || null : null,
    notes: orNull(v.notes),
  };
}

/** Every field but the code, which the API does not change. */
export function toAccountUpdateBody(v: Clean): AccountUpdateBody {
  const { accountCode: _code, ...rest } = toAccountCreateBody(v);
  void _code;
  return rest;
}

export function AccountDialog({
  open,
  onOpenChange,
  clientId,
  account,
  holderId,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  clientId: string;
  /** Given to edit this account; left out to add one. */
  account?: AccountOut;
  /** The holder to start with when adding from a holder's page. */
  holderId?: string;
}) {
  const queryClient = useQueryClient();
  const editing = Boolean(account);
  const holders = useHoldersListHolders(clientId, { query: { enabled: open } });
  const products = useProductsListProducts({ query: { enabled: open } });
  const form = useForm<Values, unknown, Clean>({
    resolver: zodResolver(schema),
    defaultValues: defaults(account, holderId),
  });
  const { reset } = form;
  // Start from the account as it is when the dialog opens; a refetch while it is open must not
  // wipe what the user has typed.
  const latest = useRef({ account, holderId });
  latest.current = { account, holderId };
  useEffect(() => {
    if (open) reset(defaults(latest.current.account, latest.current.holderId));
  }, [open, reset]);
  const { errors } = form.formState;

  const save = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean): Promise<EnvelopeAccountOut> =>
      account
        ? accountsUpdateAccount(account.id, toAccountUpdateBody(v), {
            headers: { "Content-Type": "application/json", "If-Match": String(account.dataVersion) },
          })
        : accountsCreateAccount(clientId, toAccountCreateBody(v)),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: getAccountsListAccountsQueryKey(clientId) });
      void queryClient.invalidateQueries({ queryKey: getAccountsGetAccountQueryKey(r.data.id) });
      void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/products"] }); // use counts
    },
  });

  const close = (next: boolean) => {
    if (!next && save.isPending) return; // Esc must not drop a save that is still running
    if (!next) {
      form.reset(defaults(account, holderId));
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
    name: "holderId" | "productId" | "accountType" | "depository" | "isAdvised" | "status",
    id: string,
    text: string,
    options: [string, string][],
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
              {options.map(([key, label]) => (
                <SelectItem key={key} value={key}>{label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      />
      {error ? <p role="alert" className="text-sm text-destructive">{error}</p> : null}
    </div>
  );

  const closed = form.watch("status") === "closed";
  const holderOptions: [string, string][] = (holders.data?.data ?? []).map((h) => [
    h.id,
    `${h.holderCode} · ${h.name}`,
  ]);
  // A closed product stays listed when this account already uses it.
  const productOptions: [string, string][] = [
    [NONE, "No product"],
    ...(products.data?.data ?? [])
      .filter((p) => p.status === "active" || p.id === account?.productId)
      .map((p): [string, string] => [p.id, p.name]),
  ];
  const apiError = save.isError ? toApiError(save.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit account ${account?.accountCode}` : "Add account"}</DialogTitle>
          <DialogDescription>
            Where a holder&apos;s assets sit: a demat, PMS, mutual fund folio, bank or other account.
          </DialogDescription>
        </DialogHeader>
        <form id="account-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
            <FormField id="account-code" label="Account Code" autoComplete="off" placeholder="e.g. SHAH-DMT-ZER"
              disabled={editing} hint={editing ? "Changed only by an Admin." : undefined}
              error={errors.accountCode?.message} {...form.register("accountCode")} />
            {select("holderId", "account-holder", "Holder", holderOptions, errors.holderId?.message)}
            {select("accountType", "account-type", "Account type", Object.entries(ACCOUNT_TYPE_LABEL))}
            {select("productId", "account-product", "Product (PMS accounts)", productOptions, errors.productId?.message)}
            <FormField id="account-provider" label="Provider" autoComplete="off" placeholder="e.g. Zerodha"
              error={errors.provider?.message} {...form.register("provider")} />
            <FormField id="account-label" label="Label (optional)" autoComplete="off"
              placeholder="e.g. Zerodha demat" error={errors.label?.message} {...form.register("label")} />
            <FormField id="account-ref" label="External Ref (optional)" autoComplete="off"
              placeholder="DP ID + client ID, folio, OFIN" error={errors.externalRef?.message}
              {...form.register("externalRef")} />
            {select("depository", "account-depository", "Depository", [[NONE, "Not set"], ["NSDL", "NSDL"], ["CDSL", "CDSL"]])}
            <FormField id="account-dpid" label="DP ID (optional)" autoComplete="off" error={errors.dpId?.message}
              {...form.register("dpId")} />
            <FormField id="account-currency" label="Currency" autoComplete="off" maxLength={3} placeholder="INR"
              error={errors.currency?.message} {...form.register("currency")} />
            {select("isAdvised", "account-advised", "Advised by CREST", [["true", "Yes"], ["false", "No (memo)"]])}
            <div className="grid gap-1.5">
              <FormField id="account-sleeve" label="Sleeve (optional)" autoComplete="off" list="sleeve-list"
                error={errors.sleeve?.message} {...form.register("sleeve")} />
              <datalist id="sleeve-list">
                {SLEEVE_SUGGESTIONS.map((s) => (<option key={s} value={s} />))}
              </datalist>
            </div>
            {select("status", "account-status", "Status", Object.entries(ACCOUNT_STATUS_LABEL))}
            <FormField id="account-opened" label="Opened on (optional)" type="date" max={todayInIndia()}
              error={errors.openedOn?.message} {...form.register("openedOn")} />
            <FormField id="account-closed" label="Closed on" type="date" max={todayInIndia()} disabled={!closed}
              error={errors.closedOn?.message} {...form.register("closedOn")} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="account-notes">Notes</Label>
            <textarea
              id="account-notes"
              rows={2}
              className="min-h-14 rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive"
              aria-invalid={errors.notes ? true : undefined}
              aria-describedby={errors.notes ? "account-notes-error" : undefined}
              {...form.register("notes")}
            />
            {errors.notes ? (
              <p id="account-notes-error" role="alert" className="text-sm text-destructive">{errors.notes.message}</p>
            ) : null}
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="account-form" disabled={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add account"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
