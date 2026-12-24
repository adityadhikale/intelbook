"use client";

// Commit and Discard (PLAN.md §10.3). Commit is enabled only when nothing stands in the way;
// what does is listed. Both ask first and say which client is affected.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useUploadsCommitUpload, useUploadsDiscardUpload, useUploadsGetReview } from "@/api/generated/intelbook";
import type { UploadOut } from "@/api/generated/model";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { formatNumber } from "@/lib/format";
import { toApiError } from "@/services/api";

type Dialog = "commit" | "discard" | null;

export function CommitBar({ upload }: { upload: UploadOut }) {
  const queryClient = useQueryClient();
  const review = useUploadsGetReview(upload.id, { query: { meta: { silent: true } } });
  const commit = useUploadsCommitUpload();
  const discard = useUploadsDiscardUpload();
  const [dialog, setDialog] = useState<Dialog>(null);
  const [reason, setReason] = useState("");
  const blockers = review.data?.data?.blockers ?? [];
  const ready = review.isSuccess && blockers.length === 0;
  const busy = commit.isPending || discard.isPending;
  const error = dialog === "commit" ? commit.error : dialog === "discard" ? discard.error : null;

  async function refresh() {
    await queryClient.invalidateQueries({
      predicate: (q) => String(q.queryKey[0]).startsWith(`/api/v1/intelbook/uploads/${upload.id}`),
    });
  }
  async function doCommit() {
    try {
      await commit.mutateAsync({ uploadId: upload.id });
      setDialog(null);
    } catch {
      await refresh(); // the reasons may have changed: show them
      return;
    }
    await refresh();
  }
  async function doDiscard() {
    try {
      await discard.mutateAsync({ uploadId: upload.id, data: { reason: reason.trim() || null } });
      setDialog(null);
    } catch {
      return;
    }
    await refresh();
  }

  const batches = review.data?.data?.batches ?? [];
  // A file may hold several dates of one account: only the latest is its value.
  const latest = new Map<string, (typeof batches)[number]>();
  for (const b of batches) {
    const account = b.accountCode ?? b.id;
    const seen = latest.get(account);
    if (!seen || (b.asOfDate ?? "") > (seen.asOfDate ?? "")) latest.set(account, b);
  }
  const accounts = latest.size;
  const sum = (key: "valueBefore" | "valueAfter") =>
    [...latest.values()].reduce((total, b) => total + Number(b[key] ?? 0), 0);
  const when = accounts < batches.length ? " (latest date of each account)" : "";
  const effect =
    accounts > 0
      ? ` ${accounts} ${accounts === 1 ? "account" : "accounts"}; total value ${formatNumber(sum("valueBefore"))} → ${formatNumber(sum("valueAfter"))}${when}.`
      : "";
  const who = upload.clientName ? `${upload.clientName} (${upload.clientCode})` : "this client";
  return (
    <section aria-label="Commit" className="grid gap-3 rounded-lg border p-4">
      {blockers.length > 0 ? (
        <div className="grid gap-1 text-sm">
          <p className="font-medium">Before this can be committed:</p>
          <ul className="list-disc pl-5">
            {blockers.map((b) => (
              <li key={b.code}>{b.message}</li>
            ))}
          </ul>
        </div>
      ) : review.isSuccess ? (
        <p className="text-sm">Everything is in order. Committing saves the holdings in this file.</p>
      ) : null}
      <div className="flex flex-wrap gap-3">
        <Button disabled={!ready || busy} onClick={() => { commit.reset(); setDialog("commit"); }}>Commit</Button>
        <Button variant="outline" disabled={busy} onClick={() => { discard.reset(); setDialog("discard"); }}>Discard</Button>
      </div>

      <AlertDialog open={dialog !== null} onOpenChange={(open) => (open || busy ? undefined : setDialog(null))}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{dialog === "commit" ? `Commit to ${who}?` : "Discard this upload?"}</AlertDialogTitle>
            <AlertDialogDescription>
              {dialog === "commit"
                ? `${upload.addedCount} added, ${upload.updatedCount} updated and ${upload.removedCount} removed lines will be saved for ${who} as new versions.${effect} Earlier versions are kept.`
                : "Nothing in this file will be saved. The upload is kept for the record."}
            </AlertDialogDescription>
          </AlertDialogHeader>
          {dialog === "discard" ? (
            <Input
              aria-label="Reason (optional)"
              placeholder="Reason (optional)"
              maxLength={500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          ) : null}
          {error ? <p role="alert" className="text-sm text-destructive">{toApiError(error).message}</p> : null}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
            <Button
              variant={dialog === "discard" ? "destructive" : "default"}
              disabled={busy}
              onClick={() => void (dialog === "commit" ? doCommit() : doDiscard())}
            >
              {dialog === "commit" ? "Commit" : "Discard"}
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
