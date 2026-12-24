"use client";

// Upload wizard, step 3 (PLAN.md §19.6): poll the upload every 3 seconds until the worker has
// read it. Stops after 3 failed polls in a row and says so (with a retry); gives up waiting
// after 5 minutes. Then shows what was found; the review screen joins in the next slice.
import Link from "next/link";
import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";

import { useUploadsGetUpload, useUploadsListIssues, useUploadsReprocess } from "@/api/generated/intelbook";
import { CommitBar } from "@/components/uploads/CommitBar";
import { IssueList } from "@/components/uploads/IssueList";
import { ReviewPanel } from "@/components/uploads/ReviewPanel";
import { Steps } from "@/components/uploads/Steps";
import { UploadStatusBadge } from "@/components/uploads/UploadStatusBadge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { downloadErrorFile } from "@/lib/uploads";
import { toApiError } from "@/services/api";

export const POLL_MS = 3000;
export const GIVE_UP_AFTER_MS = 5 * 60_000;
const MAX_FAILURES = 3;
const WORKING = new Set(["uploaded", "processing"]);
const STEP: Record<string, 4 | 5> = { review_required: 4, discarded: 4, committed: 5 };

export function UploadProgress({ id }: { id: string }) {
  const [failures, setFailures] = useState(0);
  const [timedOut, setTimedOut] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [decided, setDecided] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const queryClient = useQueryClient();
  const reprocess = useUploadsReprocess();
  const started = useRef(Date.now());
  const query = useUploadsGetUpload(id, {
    query: {
      meta: { silent: true },
      retry: false,
      refetchInterval: (q) => {
        const status = q.state.data?.data?.status;
        const stop = timedOut || failures >= MAX_FAILURES || (status !== undefined && !WORKING.has(status));
        return stop ? false : POLL_MS;
      },
    },
  });
  const upload = query.data?.data;
  const working = upload ? WORKING.has(upload.status) : false;

  // Count failed polls in a row; a good answer starts the count again.
  useEffect(() => {
    if (query.isError) setFailures((n) => n + 1);
    else if (query.isSuccess) setFailures(0);
  }, [query.isError, query.isSuccess, query.errorUpdatedAt, query.dataUpdatedAt]);
  useEffect(() => {
    if (!working) return;
    const left = GIVE_UP_AFTER_MS - (Date.now() - started.current);
    const t = setTimeout(() => setTimedOut(true), Math.max(0, left));
    return () => clearTimeout(t);
  }, [working, attempt]);

  // Issues, review and changes asked for while the checks ran again were empty or of the old
  // run. Once a run is finished, ask for them again.
  const finished = upload && !working ? `${id}:${upload.run}` : null;
  const lastFinished = useRef<string | null>(null);
  const wasWorking = useRef(false);
  useEffect(() => {
    if (working) wasWorking.current = true;
    if (finished === null) return;
    if (wasWorking.current || (lastFinished.current !== null && lastFinished.current !== finished)) {
      void queryClient.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).startsWith(`/api/v1/intelbook/uploads/${id}/`),
      });
    }
    wasWorking.current = false;
    lastFinished.current = finished;
  }, [finished, id, queryClient, working]);

  const issues = useUploadsListIssues(id, { query: { enabled: Boolean(upload) && !working, meta: { silent: true } } });
  const all = issues.data?.data ?? [];

  async function rerun() {
    try {
      await reprocess.mutateAsync({ uploadId: id });
    } catch {
      return; // shown below
    }
    setDecided(false);
    started.current = Date.now();
    setFailures(0);
    setTimedOut(false);
    setAttempt((n) => n + 1);
    // The upload, its issues, review and changes all belong to a new run now.
    await queryClient.invalidateQueries({
      predicate: (q) => String(q.queryKey[0]).startsWith(`/api/v1/intelbook/uploads/${id}`),
    });
  }

  async function markedFile() {
    setFileError(null);
    try {
      await downloadErrorFile(id);
    } catch (e) {
      setFileError(toApiError(e).message);
    }
  }

  function retry() {
    started.current = Date.now();
    setFailures(0);
    setTimedOut(false);
    setAttempt((n) => n + 1); // a new five minutes
    void query.refetch();
  }

  if (failures >= MAX_FAILURES) {
    return (
      <div className="mx-auto grid w-full max-w-[900px] gap-3" role="alert">
        <Steps current={3} />
        <h1 className="text-lg font-semibold">The upload status could not be loaded</h1>
        <p className="text-sm text-muted-foreground">
          {query.error ? toApiError(query.error).message : "Check your connection and try again."} The file
          was received.
        </p>
        <div><Button onClick={retry}>Try again</Button></div>
      </div>
    );
  }
  if (query.isLoading || !upload) {
    return <p className="text-sm text-muted-foreground" role="status">Loading upload…</p>;
  }

  return (
    <div className="mx-auto grid w-full max-w-[900px] gap-6">
      <h1 className="text-2xl font-semibold">Upload</h1>
      <Steps current={STEP[upload.status] ?? 3} />

      <section aria-label="Upload" className="grid gap-3 rounded-lg border p-4">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-medium">{upload.originalFilename ?? "Upload"}</span>
          <UploadStatusBadge status={upload.status} />
        </div>
        <p className="text-xs text-muted-foreground">
          Uploaded by {upload.uploadedBy} on {formatDateTime(upload.uploadedAt)}
        </p>

        {working && !timedOut ? (
          <p role="status" className="text-sm">Reading your file… this takes a few seconds.</p>
        ) : null}
        {working && timedOut ? (
          <div role="alert" className="grid gap-2 text-sm">
            <p>This is taking longer than expected. The file is safe; it is still waiting to be read.</p>
            <div><Button variant="outline" onClick={retry}>Check again</Button></div>
          </div>
        ) : null}
        {upload.status === "failed" ? (
          <p role="alert" className="text-sm text-destructive">
            The file could not be read{upload.failureDetail ? ` (${upload.failureDetail})` : ""}. Upload it
            again, or ask an Admin if it keeps failing.
          </p>
        ) : null}

        {upload.status === "review_required" ? (
          <div className="grid gap-3">
            {upload.clientName ? (
              <div className="grid gap-0.5">
                <span className="text-xs text-muted-foreground">Client</span>
                <span className="text-xl font-semibold">
                  {upload.clientName}{" "}
                  <span className="font-normal tabular-nums text-muted-foreground">{upload.clientCode}</span>
                </span>
              </div>
            ) : (
              <p className="text-sm text-muted-foreground">
                No existing client was found for this file.
              </p>
            )}
            <p className="text-sm tabular-nums">
              {upload.rowCount} rows read · {upload.addedCount} added · {upload.updatedCount} updated ·{" "}
              {upload.removedCount} removed · {upload.warningCount} warnings · {upload.errorCount} errors
              {upload.templateVersion ? ` · template ${upload.templateVersion}` : ""}
            </p>
            {upload.errorCount > 0 ? (
              <p className="text-sm">
                This file has errors and cannot be committed. Fix them in the file and upload it again.
              </p>
            ) : null}
          </div>
        ) : null}
      </section>

      {upload.status === "review_required" && decided ? (
        <div role="status" className="flex flex-wrap items-center gap-3 rounded-lg border bg-muted/40 p-3 text-sm">
          <span>Your decisions are saved. Re-run the checks to apply them.</span>
          <Button size="sm" disabled={reprocess.isPending} onClick={() => void rerun()}>Re-run checks</Button>
        </div>
      ) : null}
      {reprocess.isError ? (
        <p role="alert" className="text-sm text-destructive">{toApiError(reprocess.error).message}</p>
      ) : null}

      {upload.status === "review_required" ? <ReviewPanel uploadId={id} onDecided={() => setDecided(true)} /> : null}
      {upload.status === "review_required" && upload.clientId ? <CommitBar upload={upload} /> : null}
      {upload.status === "committed" ? (
        <p role="status" className="text-sm">This upload was committed{upload.clientName ? ` to ${upload.clientName}` : ""}.</p>
      ) : null}
      {upload.status === "discarded" ? <p role="status" className="text-sm">{upload.expired ? "This upload was left in review too long and was discarded automatically. Send the file again if you still need it." : "This upload was discarded."}</p> : null}

      {(() => {
        const common = { uploadId: id, staleOverridden: upload.staleOverridden };
        const review = upload.status === "review_required";
        return (
          <>
            <IssueList title="Errors" issues={all.filter((i) => i.level === "error")} {...common} />
            <IssueList title="Decisions needed" issues={all.filter((i) => i.level === "decision")} {...common} canDecide={review} />
            <IssueList title="Warnings" issues={all.filter((i) => i.level === "warning")} {...common} canAcknowledge={review} />
            <IssueList title="Notes" issues={all.filter((i) => i.level === "info")} {...common} />
          </>
        );
      })()}

      {fileError ? <p role="alert" className="text-sm text-destructive">{fileError}</p> : null}
      <div className="flex flex-wrap gap-3">
        {upload.status === "review_required" ? (
          <>
            <Button variant="outline" disabled={reprocess.isPending} onClick={() => void rerun()}>Re-run checks</Button>
            {upload.errorCount + upload.warningCount > 0 ? (
              <Button variant="outline" onClick={() => void markedFile()}>Download file with problems marked</Button>
            ) : null}
          </>
        ) : null}
        <Button asChild variant="outline">
          <Link href="/uploads">Upload another file</Link>
        </Button>
        {upload.clientId ? (
          <Button asChild variant="ghost">
            <Link href={`/clients/${upload.clientId}`}>Go to the client</Link>
          </Button>
        ) : null}
      </div>
    </div>
  );
}
