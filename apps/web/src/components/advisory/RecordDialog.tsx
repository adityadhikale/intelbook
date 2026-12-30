"use client";

// One dialog for adding or editing an advisory record from a list of field definitions, and
// one for archiving with a reason (PLAN.md §17). An edit sends only what changed, with the
// reason it needs; a blank optional field is sent as null, which clears it.
import { useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { Option } from "@/lib/advisory";
import { toApiError } from "@/services/api";

export interface FieldDef {
  key: string;
  label: string;
  kind: "text" | "area" | "select" | "date";
  options?: Option[];
  required?: boolean;
  /** For a select: the label of the blank choice; a required select has one only when given. */
  blank?: string;
  wide?: boolean;
}

export type Values = Record<string, string>;
const CONTROL = "h-9 w-full rounded-md border bg-background px-3 text-sm";

export function FieldControl({
  field, value, onChange, error,
}: {
  field: FieldDef;
  value: string;
  onChange: (value: string) => void;
  error?: string;
}) {
  const id = `f-${field.key}`;
  return (
    <div className={`grid gap-1.5 ${field.wide || field.kind === "area" ? "sm:col-span-2" : ""}`}>
      <Label htmlFor={id}>
        {field.label}
        {field.required ? <span aria-hidden="true"> *</span> : null}
      </Label>
      {field.kind === "area" ? (
        <textarea
          id={id}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          rows={3}
          aria-invalid={error ? true : undefined}
          className="min-h-20 w-full rounded-md border bg-background px-3 py-2 text-sm"
        />
      ) : field.kind === "select" ? (
        <select id={id} value={value} onChange={(e) => onChange(e.target.value)} className={CONTROL}>
          {field.required && !field.blank ? null : <option value="">{field.blank ?? "—"}</option>}
          {(field.options ?? []).map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>
          ))}
        </select>
      ) : (
        <Input
          id={id}
          type={field.kind === "date" ? "date" : "text"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          aria-invalid={error ? true : undefined}
        />
      )}
      {error ? <p className="text-xs text-destructive" role="alert">{error}</p> : null}
    </div>
  );
}

export function RecordDialog({
  title, description, fields, initial, saving, onSubmit, onClose,
}: {
  title: string;
  description?: string;
  fields: FieldDef[];
  /** Present when editing: the current values (as text) and a reason is then required. */
  initial?: Values;
  saving?: boolean;
  onSubmit: (payload: Record<string, string | null>, reason: string) => Promise<void>;
  onClose: () => void;
}) {
  const editing = initial !== undefined;
  const [values, setValues] = useState<Values>(
    Object.fromEntries(
      fields.map((f) => [
        f.key,
        initial?.[f.key] ?? (f.kind === "select" && f.required ? (f.options?.[0]?.value ?? "") : ""),
      ]),
    ),
  );
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    const found: Record<string, string> = {};
    for (const f of fields) {
      if (f.required && !values[f.key].trim()) found[f.key] = "This is required.";
    }
    if (editing && reason.trim().length < 3) found.reason = "Give a reason of at least 3 characters.";
    setErrors(found);
    if (Object.keys(found).length > 0) return;
    const payload: Record<string, string | null> = {};
    for (const f of fields) {
      const now = values[f.key].trim();
      if (editing) {
        if (now !== (initial?.[f.key] ?? "").trim()) payload[f.key] = now === "" ? null : now;
      } else if (now !== "") {
        payload[f.key] = now;
      }
    }
    setBusy(true);
    setFailure(null);
    try {
      await onSubmit(payload, reason.trim());
    } catch (error) {
      setFailure(toApiError(error).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !busy ? onClose() : undefined)}>
      <DialogContent className="gap-5 sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {description ? <DialogDescription>{description}</DialogDescription> : null}
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <div className="grid gap-4 sm:grid-cols-2">
            {fields.map((f) => (
              <FieldControl
                key={f.key}
                field={f}
                value={values[f.key]}
                error={errors[f.key]}
                onChange={(v) => setValues((prev) => ({ ...prev, [f.key]: v }))}
              />
            ))}
          </div>
          {editing ? (
            <FieldControl
              field={{ key: "reason", label: "Reason for the change", kind: "text", required: true, wide: true }}
              value={reason}
              onChange={setReason}
              error={errors.reason}
            />
          ) : null}
          {failure ? <p className="text-sm text-destructive" role="alert">{failure}</p> : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy || saving}>Cancel</Button>
            <Button type="submit" disabled={busy || saving}>{editing ? "Save changes" : "Add"}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function ArchiveDialog({
  title, onConfirm, onClose, description, confirmLabel = "Archive",
}: {
  title: string;
  onConfirm: (reason: string) => Promise<void>;
  onClose: () => void;
  description?: string;
  confirmLabel?: string;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (reason.trim().length < 3) {
      setError("Give a reason of at least 3 characters.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onConfirm(reason.trim());
    } catch (err) {
      setError(toApiError(err).message);
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (!open && !busy ? onClose() : undefined)}>
      <DialogContent className="gap-5 sm:max-w-md">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>
            {description ??
              "It leaves the lists but is kept, with who archived it and why. Nothing is deleted for good."}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} noValidate className="grid gap-4">
          <FieldControl
            field={{ key: "archive-reason", label: "Reason", kind: "text", required: true }}
            value={reason}
            onChange={setReason}
            error={error ?? undefined}
          />
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>Cancel</Button>
            <Button type="submit" variant="destructive" disabled={busy}>{confirmLabel}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
