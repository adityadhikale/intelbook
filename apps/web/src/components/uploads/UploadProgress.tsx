"use client";

// Upload wizard, step 3 (PLAN.md §19.6): poll the upload every 3 seconds until the worker has
// read it. Stops after 3 failed polls in a row and says so (with a retry); gives up waiting
// after 5 minutes. Then shows what was found; the review screen joins in the next slice.
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { useUploadsGetUpload, useUploadsListIssues } from "@/api/generated/intelbook";
import type { UploadIssueOut } from "@/api/generated/model";
import { ReviewPanel } from "@/components/uploads/ReviewPanel";
import { Steps } from "@/components/uploads/Steps";
import { UploadStatusBadge } from "@/components/uploads/UploadStatusBadge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { toApiError } from "@/services/api";

export const POLL_MS = 3000;
export const GIVE_UP_AFTER_MS = 5 * 60_000;
const MAX_FAILURES = 3;
const WORKING = new Set(["uploaded", "processing"]);

function where(issue: UploadIssueOut): string {
  const parts = [issue.sheetName, issue.rowNumber ? `row ${issue.rowNumber}` : null];
  return parts.filter(Boolean).join(", ");
}

function IssueList({ title, issues }: { title: string; issues: UploadIssueOut[] }) {
  if (issues.length === 0) return null;
  return (
    <section aria-label={title} className="grid gap-2">
      <h2 className="text-base font-semibold">
        {title} <span className="font-normal text-muted-foreground tabular-nums">({issues.length})</span>
      </h2>
      <ul className="divide-y rounded-lg border">
        {issues.map((i) => (
          <li key={i.id} className="grid gap-0.5 px-3 py-2 text-sm">
            <span>
              <Badge variant="outline" className="mr-2 font-normal tabular-nums">{i.code}</Badge>
              {i.message}
            </span>
            {where(i) ? <span className="text-xs text-muted-foreground">{where(i)}</span> : null}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function UploadProgress({ id }: { id: string }) {
  const [failures, setFailures] = useState(0);
  const [timedOut, setTimedOut] = useState(false);
  const [attempt, setAttempt] = useState(0);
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

  const issues = useUploadsListIssues(id, { query: { enabled: Boolean(upload) && !working, meta: { silent: true } } });
  const all = issues.data?.data ?? [];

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
      <Steps current={3} />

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

      {upload.status === "review_required" ? <ReviewPanel uploadId={id} /> : null}

      <IssueList title="Errors" issues={all.filter((i) => i.level === "error")} />
      <IssueList title="Decisions needed" issues={all.filter((i) => i.level === "decision")} />
      <IssueList title="Warnings" issues={all.filter((i) => i.level === "warning")} />
      <IssueList title="Notes" issues={all.filter((i) => i.level === "info")} />

      <div className="flex flex-wrap gap-3">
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
