"use client";

// Add or edit a holder (PLAN.md M2, §9.3 Holders sheet). Analyst and Admin. The PAN is typed
// in full but never shown again: the page shows XXXXXX234F, and only an Admin can reveal it.
import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  getHoldersGetHolderQueryKey,
  getHoldersListHoldersQueryKey,
  holdersCreateHolder,
  holdersUpdateHolder,
} from "@/api/generated/intelbook";
import type {
  EnvelopeHolderOut,
  HolderCreateBody,
  HolderOut,
  HolderUpdateBody,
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
  cleanPan,
  HOLDER_CODE_PATTERN,
  HOLDER_TYPE_LABEL,
  PAN_PATTERN,
  TAX_STATUS_LABEL,
  warningsOf,
} from "@/lib/holders";
import { toApiError } from "@/services/api";

const NONE = "none";

const schema = z.object({
  holderCode: z
    .string()
    .transform((v) => v.trim().toUpperCase())
    .refine((v) => HOLDER_CODE_PATTERN.test(v), "2 to 12 letters, digits or hyphens, e.g. RISHI."),
  name: z.string().trim().min(1, "Enter the holder's name.").max(200, "Keep the name under 200 characters."),
  holderType: z.string().min(1, "Choose the holder type."),
  relation: z.string().max(100, "Keep this under 100 characters."),
  pan: z.string().transform(cleanPan),
  removePan: z.boolean(),
  dateOfBirth: z.string().refine((v) => !v || v <= todayInIndia(), "The date of birth cannot be in the future."),
  taxStatus: z.string(),
  kycStatus: z.string().max(100, "Keep this under 100 characters."),
  notes: z.string().max(2000, "Keep notes under 2,000 characters."),
}).superRefine((v, ctx) => {
  // A PAN being removed is not checked.
  if (!v.removePan && v.pan !== "" && !PAN_PATTERN.test(v.pan)) {
    ctx.addIssue({ code: "custom", path: ["pan"], message: "5 letters, 4 digits and a letter, e.g. ABCDE1234F." });
  }
});
type Values = z.input<typeof schema>;
type Clean = z.output<typeof schema>;

function defaults(holder?: HolderOut): Values {
  return {
    holderCode: holder?.holderCode ?? "",
    name: holder?.name ?? "",
    holderType: holder?.holderType ?? "individual",
    relation: holder?.relation ?? "",
    pan: "",
    removePan: false,
    dateOfBirth: holder?.dateOfBirth ?? "",
    taxStatus: holder?.taxStatus ?? NONE,
    kycStatus: holder?.kycStatus ?? "",
    notes: holder?.notes ?? "",
  };
}

const orNull = (v: string) => (v.trim() ? v.trim() : null);

export function toHolderCreateBody(v: Clean): HolderCreateBody {
  return {
    holderCode: v.holderCode,
    name: v.name,
    holderType: v.holderType as HolderCreateBody["holderType"],
    relation: orNull(v.relation),
    pan: v.pan || null,
    dateOfBirth: v.dateOfBirth || null,
    taxStatus: v.taxStatus === NONE ? null : (v.taxStatus as HolderCreateBody["taxStatus"]),
    kycStatus: orNull(v.kycStatus),
    notes: orNull(v.notes),
  };
}

/** Every field but the code; the PAN only when a new one is typed or it is being removed. */
export function toHolderUpdateBody(v: Clean): HolderUpdateBody {
  const { holderCode: _code, pan, ...rest } = toHolderCreateBody(v);
  void _code;
  const body: HolderUpdateBody = rest;
  if (v.removePan) body.pan = null;
  else if (pan) body.pan = pan;
  return body;
}

export function HolderDialog({
  open,
  onOpenChange,
  clientId,
  holder,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  clientId: string;
  /** Given to edit this holder; left out to add one. */
  holder?: HolderOut;
}) {
  const queryClient = useQueryClient();
  const editing = Boolean(holder);
  const form = useForm<Values, unknown, Clean>({ resolver: zodResolver(schema), defaultValues: defaults(holder) });
  const { reset } = form;
  // Start from the holder as it is when the dialog opens; a refetch while it is open must not
  // wipe what the user has typed.
  const latest = useRef(holder);
  latest.current = holder;
  useEffect(() => {
    if (open) reset(defaults(latest.current));
  }, [open, reset]);
  const { errors } = form.formState;

  const save = useMutation({
    meta: { silent: true },
    mutationFn: (v: Clean): Promise<EnvelopeHolderOut> =>
      holder
        ? holdersUpdateHolder(holder.id, toHolderUpdateBody(v), {
            headers: { "Content-Type": "application/json", "If-Match": String(holder.dataVersion) },
          })
        : holdersCreateHolder(clientId, toHolderCreateBody(v)),
    onSuccess: (r) => {
      void queryClient.invalidateQueries({ queryKey: getHoldersListHoldersQueryKey(clientId) });
      void queryClient.invalidateQueries({ queryKey: getHoldersGetHolderQueryKey(r.data.id) });
    },
  });

  const close = (next: boolean) => {
    if (!next && save.isPending) return; // Esc must not drop a save that is still running
    if (!next) {
      form.reset(defaults(holder));
      save.reset();
    }
    onOpenChange(next);
  };

  const submit = form.handleSubmit((values) =>
    save.mutate(values, {
      onSuccess: (r) => {
        toast.success(r.message);
        warningsOf(r.meta).forEach((w) => toast.warning(w, { duration: 10000 }));
        form.reset(defaults(r.data));
        save.reset();
        onOpenChange(false);
      },
    }),
  );

  const select = (name: "holderType" | "taxStatus", id: string, text: string,
                  options: Record<string, string>, none?: string) => (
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
              {none ? <SelectItem value={NONE}>{none}</SelectItem> : null}
              {Object.entries(options).map(([key, label]) => (
                <SelectItem key={key} value={key}>{label}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        )}
      />
    </div>
  );

  const removing = form.watch("removePan");
  const apiError = save.isError ? toApiError(save.error) : null;
  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{editing ? `Edit holder ${holder?.holderCode}` : "Add holder"}</DialogTitle>
          <DialogDescription>
            A legal owner inside this client: a person, HUF, company, trust, LLP or partnership.
          </DialogDescription>
        </DialogHeader>
        <form id="holder-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={apiError?.message ?? null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
            <FormField id="holder-code" label="Holder Code" autoComplete="off" placeholder="e.g. RISHI"
              disabled={editing} hint={editing ? "Changed only by an Admin." : undefined}
              error={errors.holderCode?.message} {...form.register("holderCode")} />
            <div className="sm:col-span-2">
              <FormField id="holder-name" label="Holder name" autoComplete="off" placeholder="e.g. Rishi Dummy"
                error={errors.name?.message} {...form.register("name")} />
            </div>
            {select("holderType", "holder-type", "Holder type", HOLDER_TYPE_LABEL)}
            <FormField id="holder-relation" label="Relation (optional)" autoComplete="off"
              placeholder="e.g. Self, Spouse" error={errors.relation?.message} {...form.register("relation")} />
            <FormField id="holder-dob" label="Date of birth (optional)" type="date" max={todayInIndia()}
              error={errors.dateOfBirth?.message} {...form.register("dateOfBirth")} />
            <div className="grid content-start gap-1.5">
              <FormField id="holder-pan" label={editing ? "New PAN (optional)" : "PAN (optional)"}
                autoComplete="off" spellCheck={false} placeholder="ABCDE1234F" disabled={removing}
                hint={editing && holder?.panMasked ? `Leave empty to keep ${holder.panMasked}.` : undefined}
                error={errors.pan?.message} {...form.register("pan")} />
              {editing && holder?.panMasked ? (
                <label className="flex items-center gap-2 text-sm text-muted-foreground">
                  <input type="checkbox" className="size-4 accent-primary" {...form.register("removePan")} />
                  Remove the PAN
                </label>
              ) : null}
            </div>
            {select("taxStatus", "holder-tax", "Tax status", TAX_STATUS_LABEL, "Not set")}
            <FormField id="holder-kyc" label="KYC status (optional)" autoComplete="off"
              placeholder="e.g. Verified" error={errors.kycStatus?.message} {...form.register("kycStatus")} />
          </div>
          <div className="grid gap-1.5">
            <Label htmlFor="holder-notes">Notes</Label>
            <textarea
              id="holder-notes"
              rows={2}
              className="min-h-14 rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 aria-invalid:border-destructive"
              aria-invalid={errors.notes ? true : undefined}
              aria-describedby={errors.notes ? "holder-notes-error" : undefined}
              {...form.register("notes")}
            />
            {errors.notes ? (
              <p id="holder-notes-error" role="alert" className="text-sm text-destructive">{errors.notes.message}</p>
            ) : null}
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={save.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="holder-form" disabled={save.isPending}>
            {save.isPending ? "Saving…" : editing ? "Save changes" : "Add holder"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
