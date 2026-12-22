"use client";

// One group of issues on the review screen (PLAN.md §10.3). Warnings can be acknowledged, one
// at a time or by code; a stale file is cleared by an Admin with a reason, not acknowledged.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  getUploadsGetUploadQueryKey,
  useUploadsAcknowledgeCode,
  useUploadsAcknowledgeIssue,
  useUploadsStaleOverride,
} from "@/api/generated/intelbook";
import type { UploadIssueOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { NewClientDecision } from "@/components/uploads/NewClientDecision";
import { Input } from "@/components/ui/input";
import { usePermissions } from "@/hooks/usePermissions";
import { toApiError } from "@/services/api";

const STALE = "W-002";
const NEW_CLIENT = "D-105"; // "Create new client?"

function where(issue: UploadIssueOut): string {
  const parts = [issue.sheetName, issue.rowNumber ? `row ${issue.rowNumber}` : null];
  return parts.filter(Boolean).join(", ");
}

function Override({ uploadId, overridden }: { uploadId: string; overridden: boolean }) {
  const { role } = usePermissions();
  const queryClient = useQueryClient();
  const override = useUploadsStaleOverride();
  const [open, setOpen] = useState(false);
  const [reason, setReason] = useState("");
  if (overridden) return <span className="text-xs text-muted-foreground">Overridden by an Admin.</span>;
  if (role !== "admin") {
    return <span className="text-xs text-muted-foreground">Re-download the file, or ask an Admin to override.</span>;
  }
  async function save() {
    try {
      await override.mutateAsync({ uploadId, data: { reason } });
      await queryClient.invalidateQueries({ queryKey: getUploadsGetUploadQueryKey(uploadId) });
      setOpen(false);
    } catch {
      /* shown below */
    }
  }
  if (!open) {
    return <Button variant="outline" size="sm" className="w-fit" onClick={() => setOpen(true)}>Override…</Button>;
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <Input
        aria-label="Reason for the override"
        placeholder="Reason"
        value={reason}
        maxLength={500}
        onChange={(e) => setReason(e.target.value)}
        className="h-8 w-64"
      />
      <Button size="sm" disabled={reason.trim() === "" || override.isPending} onClick={() => void save()}>
        Override
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Cancel</Button>
      {override.isError ? (
        <span role="alert" className="text-xs text-destructive">{toApiError(override.error).message}</span>
      ) : null}
    </div>
  );
}

export function IssueList({
  title,
  issues,
  uploadId,
  staleOverridden = false,
  canAcknowledge = false,
  canDecide = false,
}: {
  title: string;
  issues: UploadIssueOut[];
  uploadId: string;
  staleOverridden?: boolean;
  canAcknowledge?: boolean;
  canDecide?: boolean;
}) {
  const queryClient = useQueryClient();
  const one = useUploadsAcknowledgeIssue();
  const many = useUploadsAcknowledgeCode();
  if (issues.length === 0) return null;

  const refresh = () =>
    queryClient.invalidateQueries({
      predicate: (q) => String(q.queryKey[0]).startsWith(`/api/v1/intelbook/uploads/${uploadId}`),
    });
  const open = issues.filter((i) => !i.acknowledged && i.code !== STALE);
  const repeated = Object.entries(
    open.reduce<Record<string, number>>((acc, i) => ({ ...acc, [i.code]: (acc[i.code] ?? 0) + 1 }), {}),
  ).filter(([, n]) => n > 1);
  const error = one.error ?? many.error;

  async function acknowledge(issue: UploadIssueOut) {
    try {
      await one.mutateAsync({ uploadId, issueId: issue.id });
      await refresh();
    } catch {
      /* shown below */
    }
  }
  async function acknowledgeAll(code: string) {
    try {
      await many.mutateAsync({ uploadId, data: { code } });
      await refresh();
    } catch {
      /* shown below */
    }
  }

  return (
    <section aria-label={title} className="grid gap-2">
      <h2 className="text-base font-semibold">
        {title} <span className="font-normal text-muted-foreground tabular-nums">({issues.length})</span>
      </h2>
      {canAcknowledge && repeated.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {repeated.map(([code, n]) => (
            <Button key={code} variant="outline" size="sm" disabled={many.isPending} onClick={() => void acknowledgeAll(code)}>
              Acknowledge all {n} of {code}
            </Button>
          ))}
        </div>
      ) : null}
      {error ? <p role="alert" className="text-sm text-destructive">{toApiError(error).message}</p> : null}
      <ul className="divide-y rounded-lg border">
        {issues.map((i) => (
          <li key={i.id} className="grid gap-1 px-3 py-2 text-sm">
            <span>
              <Badge variant="outline" className="mr-2 font-normal tabular-nums">{i.code}</Badge>
              {i.message}
            </span>
            {where(i) ? <span className="text-xs text-muted-foreground">{where(i)}</span> : null}
            {canAcknowledge && i.code === STALE ? <Override uploadId={uploadId} overridden={staleOverridden} /> : null}
            {canDecide && i.code === NEW_CLIENT ? <NewClientDecision uploadId={uploadId} /> : null}
            {canAcknowledge && i.code !== STALE ? (
              <label className="flex w-fit items-center gap-2 text-xs">
                <input
                  type="checkbox"
                  checked={i.acknowledged}
                  disabled={i.acknowledged || one.isPending}
                  onChange={() => void acknowledge(i)}
                  aria-label={`Acknowledge ${i.code}${where(i) ? `, ${where(i)}` : ""}`}
                />
                {i.acknowledged ? "Acknowledged" : "Acknowledge"}
              </label>
            ) : null}
          </li>
        ))}
      </ul>
    </section>
  );
}
