"use client";

// New client (PLAN.md v1.6 M2, journey 2). Analyst and Admin. IntelBook gives the next Client ID
// unless one is entered for an existing client. A client is in at least one business line.
import { zodResolver } from "@hookform/resolvers/zod";
import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import { Controller, useForm, type Control } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import {
  getClientsListClientsQueryKey,
  useClientsCreateClient,
  useClientsRelationshipManagers,
} from "@/api/generated/intelbook";
import type { BusinessLineIn, ClientCreateBody } from "@/api/generated/model";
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
  BUSINESS_LINE_LABEL,
  BUSINESS_LINES,
  CATEGORY_LABEL,
  CLIENT_STATUS_LABEL,
  CLIENT_TYPE_LABEL,
  LINE_CATEGORIES,
  RISK_PROFILE_LABEL,
  type BusinessLine,
} from "@/lib/clients";
import { cn } from "@/lib/utils";
import { toApiError } from "@/services/api";

const NONE = "none";

/** Today as YYYY-MM-DD in India time, to compare with a date input's value. */
export function todayInIndia(now = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Asia/Kolkata" }).format(now);
}

const lineSchema = z.object({ selected: z.boolean(), category: z.string() });

const schema = z
  .object({
    clientCode: z
      .string()
      .trim()
      .toUpperCase()
      .refine((v) => v === "" || /^CCL-\d{6}$/.test(v), "Use CCL- and 6 digits, e.g. CCL-000012."),
    name: z.string().trim().min(1, "Enter the client's name.").max(200),
    clientType: z.enum(["family", "individual", "corporate", "trust"]),
    status: z.enum(["prospect", "active", "paused", "closed"]),
    relationshipManagerId: z.string(),
    riskProfile: z.string(),
    onboardingDate: z
      .string()
      .refine((v) => v === "" || v <= todayInIndia(), "The onboarding date cannot be in the future."),
    notes: z.string().max(2000, "Keep notes under 2,000 characters."),
    lines: z.object({ ria: lineSchema, pms: lineSchema, outer_pms: lineSchema }),
  })
  .superRefine((v, ctx) => {
    const chosen = BUSINESS_LINES.filter((l) => v.lines[l].selected);
    if (chosen.length === 0) {
      ctx.addIssue({ code: "custom", path: ["lines"], message: "Choose at least one business line." });
    }
    for (const line of chosen) {
      if (LINE_CATEGORIES[line].length > 0 && !v.lines[line].category) {
        ctx.addIssue({
          code: "custom",
          path: ["lines", line, "category"],
          message: `Choose the ${BUSINESS_LINE_LABEL[line]} category.`,
        });
      }
    }
  });
type Values = z.infer<typeof schema>;

const DEFAULTS: Values = {
  clientCode: "",
  name: "",
  clientType: "family",
  status: "prospect",
  relationshipManagerId: NONE,
  riskProfile: NONE,
  onboardingDate: "",
  notes: "",
  lines: {
    ria: { selected: false, category: "" },
    pms: { selected: false, category: "" },
    outer_pms: { selected: false, category: "" },
  },
};

export function toCreateBody(v: Values): ClientCreateBody {
  const businessLines: BusinessLineIn[] = BUSINESS_LINES.filter((l) => v.lines[l].selected).map(
    (l) => ({
      businessLine: l,
      category: LINE_CATEGORIES[l].length > 0 ? (v.lines[l].category as BusinessLineIn["category"]) : null,
    }),
  );
  return {
    ...(v.clientCode ? { clientCode: v.clientCode } : {}),
    name: v.name,
    clientType: v.clientType,
    status: v.status,
    relationshipManagerId: v.relationshipManagerId === NONE ? null : v.relationshipManagerId,
    riskProfile: v.riskProfile === NONE ? null : (v.riskProfile as ClientCreateBody["riskProfile"]),
    onboardingDate: v.onboardingDate || null,
    notes: v.notes.trim() || null,
    businessLines,
  };
}

function ChoiceSelect({
  id,
  value,
  onChange,
  options,
  none,
  invalid,
}: {
  id: string;
  value: string;
  onChange: (value: string) => void;
  options: Record<string, string>;
  none?: string;
  invalid?: boolean;
}) {
  return (
    <Select value={value || undefined} onValueChange={onChange}>
      <SelectTrigger id={id} className="w-full" aria-invalid={invalid || undefined}>
        <SelectValue placeholder="Choose" />
      </SelectTrigger>
      <SelectContent>
        {none ? <SelectItem value={NONE}>{none}</SelectItem> : null}
        {Object.entries(options).map(([key, text]) => (
          <SelectItem key={key} value={key}>
            {text}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}

function LineRow({
  line,
  control,
  error,
}: {
  line: BusinessLine;
  control: Control<Values>;
  error?: string;
}) {
  const categories = LINE_CATEGORIES[line];
  return (
    <Controller
      control={control}
      name={`lines.${line}`}
      render={({ field }) => (
        <div
          className={cn(
            "grid content-start gap-2 rounded-md border p-3 transition-colors",
            field.value.selected && "border-foreground/40 bg-muted/40",
          )}
        >
          <label className="flex cursor-pointer items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="size-4 accent-primary"
              checked={field.value.selected}
              onChange={(e) =>
                field.onChange({
                  selected: e.target.checked,
                  category: e.target.checked ? field.value.category : "",
                })
              }
            />
            {BUSINESS_LINE_LABEL[line]}
          </label>
          {categories.length > 0 ? (
            <Select
              value={field.value.category || undefined}
              onValueChange={(category) => field.onChange({ selected: true, category })}
              disabled={!field.value.selected}
            >
              <SelectTrigger
                className="h-8 w-full bg-background"
                aria-label={`${BUSINESS_LINE_LABEL[line]} category`}
                aria-invalid={error ? true : undefined}
              >
                <SelectValue placeholder="Category" />
              </SelectTrigger>
              <SelectContent>
                {categories.map((c) => (
                  <SelectItem key={c} value={c}>
                    {CATEGORY_LABEL[c]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : (
            <span className="flex h-8 items-center text-sm text-muted-foreground">No category</span>
          )}
          {error ? (
            <p role="alert" className="text-xs text-destructive">
              {error}
            </p>
          ) : null}
        </div>
      )}
    />
  );
}

export function NewClientDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const people = useClientsRelationshipManagers({ query: { enabled: open } });
  const create = useClientsCreateClient({
    mutation: {
      meta: { silent: true },
      // Here, not on the call, so the list refreshes even if the dialog has gone.
      onSuccess: () => void queryClient.invalidateQueries({ queryKey: getClientsListClientsQueryKey() }),
    },
  });
  const form = useForm<Values>({ resolver: zodResolver(schema), defaultValues: DEFAULTS });
  const { errors } = form.formState;

  const close = (next: boolean) => {
    // Esc or a click outside must not drop a request that is still running.
    if (!next && create.isPending) return;
    if (!next) {
      form.reset(DEFAULTS);
      create.reset();
    }
    onOpenChange(next);
  };

  const submit = form.handleSubmit((values) =>
    create.mutate(
      { data: toCreateBody(values) },
      {
        onSuccess: (r) => {
          toast.success(r.message);
          form.reset(DEFAULTS);
          create.reset();
          onOpenChange(false);
          router.push(`/clients/${r.data.id}`);
        },
      },
    ),
  );

  const managers = Object.fromEntries((people.data?.data ?? []).map((p) => [p.id, p.fullName]));
  const select = (name: "clientType" | "status" | "relationshipManagerId" | "riskProfile",
                  id: string, text: string, options: Record<string, string>, none?: string) => (
    <div className="grid gap-1.5">
      <Label htmlFor={id}>{text}</Label>
      <Controller
        control={form.control}
        name={name}
        render={({ field }) => (
          <ChoiceSelect id={id} value={field.value} onChange={field.onChange} options={options} none={none} />
        )}
      />
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={close}>
      <DialogContent className="gap-5 sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>New client</DialogTitle>
          <DialogDescription>
            IntelBook gives the Client ID unless you enter one for an existing client. Holders and
            accounts are added from the client&apos;s page.
          </DialogDescription>
        </DialogHeader>
        <form id="new-client-form" className="grid gap-4" noValidate onSubmit={submit}>
          <FormError message={create.isError ? toApiError(create.error).message : null} />
          <div className="grid gap-x-4 gap-y-3 sm:grid-cols-3">
            <div className="sm:col-span-2">
              <FormField id="client-name" label="Client name" autoComplete="off"
                placeholder="e.g. Dummy Family Office"
                error={errors.name?.message} {...form.register("name")} />
            </div>
            <FormField id="client-code" label="Client ID (optional)" autoComplete="off"
              placeholder="Given automatically"
              error={errors.clientCode?.message} {...form.register("clientCode")} />
            {select("clientType", "client-type", "Client type", CLIENT_TYPE_LABEL)}
            {select("status", "client-status", "Status", CLIENT_STATUS_LABEL)}
            <FormField id="client-onboarding" label="Onboarding date" type="date" max={todayInIndia()}
              error={errors.onboardingDate?.message} {...form.register("onboardingDate")} />
            {select("relationshipManagerId", "client-rm", "Relationship manager", managers, "None")}
            {select("riskProfile", "client-risk", "Risk profile", RISK_PROFILE_LABEL, "Not set")}
          </div>
          <fieldset className="grid gap-1.5">
            <legend className="mb-1.5 text-sm font-medium">Business lines</legend>
            <div className="grid gap-3 sm:grid-cols-3">
              {BUSINESS_LINES.map((line) => (
                <LineRow key={line} line={line} control={form.control}
                  error={errors.lines?.[line]?.category?.message} />
              ))}
            </div>
            {errors.lines?.message || errors.lines?.root?.message ? (
              <p role="alert" className="text-sm text-destructive">
                {errors.lines?.message ?? errors.lines?.root?.message}
              </p>
            ) : null}
          </fieldset>
          <div className="grid gap-1.5">
            <Label htmlFor="client-notes">Notes</Label>
            <textarea
              id="client-notes"
              rows={2}
              className={cn(
                "w-full rounded-md border border-input bg-transparent px-3 py-2 text-sm shadow-xs outline-none",
                "focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50",
              )}
              aria-invalid={errors.notes ? true : undefined}
              aria-describedby={errors.notes ? "client-notes-error" : undefined}
              {...form.register("notes")}
            />
            {errors.notes ? (
              <p id="client-notes-error" role="alert" className="text-sm text-destructive">{errors.notes.message}</p>
            ) : null}
          </div>
        </form>
        <DialogFooter>
          <Button variant="outline" onClick={() => close(false)} disabled={create.isPending}>
            Cancel
          </Button>
          <Button type="submit" form="new-client-form" disabled={create.isPending}>
            {create.isPending ? "Creating…" : "Create client"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
