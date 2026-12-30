"use client";

// Admin → Settings (PLAN.md M11, §18.10): tolerances, thresholds and limits, by use. Only
// what was changed is sent. Settings nothing reads yet are shown, but cannot be changed.
import { useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { toast } from "sonner";

import {
  getAdminSettingsListSettingsQueryKey,
  useAdminSettingsListSettings,
  useAdminSettingsUpdateSettings,
} from "@/api/generated/intelbook";
import type { SettingOut } from "@/api/generated/model";
import { FormError } from "@/components/common/FormField";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatDateTime } from "@/lib/format";
import { refreshViewsAndConcentration } from "@/lib/refresh";
import { useAuthStore } from "@/stores/authStore";

/** A value as read-only text: "On", "Off" or 20,000. */
function shown(value: boolean | number): string {
  return typeof value === "boolean" ? (value ? "On" : "Off") : value.toLocaleString("en-IN");
}

/** What is wrong with the typed text, or null. The API checks again. */
export function settingProblem(setting: SettingOut, text: string): string | null {
  const value = text.trim();
  if (!/^\d+(\.\d+)?$/.test(value)) return "Enter a number.";
  const decimals = value.split(".")[1]?.length ?? 0;
  if (decimals > setting.decimals) {
    return setting.decimals ? `Use at most ${setting.decimals} decimal places.` : "Enter a whole number.";
  }
  const min = setting.min ?? 0;
  const max = setting.max ?? Infinity;
  if (Number(value) < min || Number(value) > max) {
    return `Enter ${min.toLocaleString("en-IN")} to ${max.toLocaleString("en-IN")}.`;
  }
  return null;
}

export function SettingsAdmin() {
  const queryClient = useQueryClient();
  const query = useAdminSettingsListSettings();
  const [typed, setTyped] = useState<Record<string, string>>({});
  const save = useAdminSettingsUpdateSettings({
    mutation: {
      meta: { silent: true }, // shown in the form
      onSuccess: (result) => {
        toast.success(result.message);
        queryClient.setQueryData(getAdminSettingsListSettingsQueryKey(), result);
        setTyped({});
        void refreshViewsAndConcentration(queryClient); // the limits
        // This tab follows a new idle limit at once; others at their next activity.
        const { me, setMe } = useAuthStore.getState();
        const idle = result.data.find((s) => s.key === "idle_timeout_minutes")?.value;
        if (me && typeof idle === "number") setMe({ ...me, idleTimeoutMinutes: idle });
      },
    },
  });

  const settings = query.data?.data ?? [];
  const groups = [...new Set(settings.map((s) => s.group))];
  const changed = settings.filter(
    (s) => typed[s.key] !== undefined && (typed[s.key].trim() === "" || Number(typed[s.key]) !== s.value),
  );
  const invalid = changed.some((s) => settingProblem(s, typed[s.key]) !== null);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (changed.length === 0 || invalid || save.isPending) return;
    save.mutate({ data: { values: Object.fromEntries(changed.map((s) => [s.key, Number(typed[s.key])])) } });
  };

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading settings…</p>;
  }
  if (query.isError) {
    return <p className="text-sm text-destructive" role="alert">Settings could not be loaded.</p>;
  }
  return (
    <form onSubmit={submit} noValidate className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold">Settings</h1>
          <p className="text-sm text-muted-foreground">
            Every change is recorded in the audit log. Uploads already checked keep their results until re-run.
          </p>
        </div>
        <div className="flex gap-2">
          <Button
            type="button"
            variant="outline"
            disabled={Object.keys(typed).length === 0 || save.isPending}
            onClick={() => {
              setTyped({});
              save.reset();
            }}
          >
            Undo changes
          </Button>
          <Button type="submit" disabled={changed.length === 0 || invalid || save.isPending}>
            {save.isPending ? "Saving…" : changed.length > 0 ? `Save ${changed.length} ${changed.length === 1 ? "change" : "changes"}` : "Save"}
          </Button>
        </div>
      </div>
      <FormError message={save.error?.message} />
      <div className="grid items-start gap-4 lg:grid-cols-2">
        {groups.map((group) => (
          <section key={group} aria-label={group} className="rounded-lg border">
            <h2 className="border-b bg-muted/60 px-4 py-2 text-sm font-medium">{group}</h2>
            <ul className="divide-y">
              {settings.filter((s) => s.group === group).map((s) => (
                <SettingRow
                  key={s.key}
                  setting={s}
                  text={typed[s.key]}
                  disabled={save.isPending}
                  onChange={(text) => setTyped((all) => ({ ...all, [s.key]: text }))}
                />
              ))}
            </ul>
          </section>
        ))}
      </div>
    </form>
  );
}

function SettingRow({
  setting: s,
  text,
  disabled,
  onChange,
}: {
  setting: SettingOut;
  text: string | undefined;
  disabled: boolean;
  onChange: (text: string) => void;
}) {
  const id = `setting-${s.key}`;
  const problem = s.editable && text !== undefined ? settingProblem(s, text) : null;
  const changedBy = s.updatedAt
    ? `Changed by ${s.updatedByName ?? "a deleted user"}, ${formatDateTime(s.updatedAt)}`
    : null;
  return (
    <li className="flex items-start justify-between gap-4 px-4 py-2.5">
      <div className="min-w-0">
        {s.editable ? (
          <label htmlFor={id} className="text-sm font-medium">{s.label}</label>
        ) : (
          <span className="text-sm font-medium text-muted-foreground">{s.label}</span>
        )}
        <p id={`${id}-help`} className="text-xs text-muted-foreground">
          {s.note ?? s.description}
          {s.editable ? ` · Default ${shown(s.default)}` : ""}
        </p>
        {changedBy ? <p className="text-xs text-muted-foreground">{changedBy}</p> : null}
        {problem ? <p id={`${id}-error`} role="alert" className="text-xs text-destructive">{problem}</p> : null}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        {s.editable ? (
          <Input
            id={id}
            inputMode="decimal"
            className="h-8 w-24 text-right tabular-nums"
            value={text ?? String(s.value)}
            disabled={disabled}
            aria-invalid={problem ? true : undefined}
            aria-describedby={problem ? `${id}-error` : `${id}-help`}
            onChange={(e) => onChange(e.target.value)}
          />
        ) : (
          <span className="text-sm text-muted-foreground tabular-nums">{shown(s.value)}</span>
        )}
        <span className="w-20 text-xs text-muted-foreground">{s.unit}</span>
      </div>
    </li>
  );
}
