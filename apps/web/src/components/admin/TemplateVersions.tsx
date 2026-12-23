"use client";

// Admin → Templates (PLAN.md M11, §9.7): the versions of the Excel template. Downloads use the
// current one; files made with another are read while it is accepted. The API checks a new spec.
import { useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import { toast } from "sonner";

import {
  getTemplateVersionsListVersionsQueryKey,
  useTemplateVersionsAddVersion,
  useTemplateVersionsChangeVersion,
  useTemplateVersionsListVersions,
} from "@/api/generated/intelbook";
import type { TemplateVersionChange, TemplateVersionOut } from "@/api/generated/model";
import { ConfirmAction, type PendingAction } from "@/components/admin/ConfirmAction";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { toApiError } from "@/services/api";

const MAX_BYTES = 1_000_000;
const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 align-top text-sm";

/** The spec in a chosen file, or why it cannot be sent. The API checks what is in it. */
export async function readSpec(file: File): Promise<Record<string, unknown> | string> {
  if (file.size > MAX_BYTES) return "The file is too large (max 1 MB).";
  try {
    const spec: unknown = JSON.parse((await file.text()).replace(/^\uFEFF/, ""));
    if (typeof spec === "object" && spec !== null && !Array.isArray(spec)) return spec as Record<string, unknown>;
  } catch {
    // Not JSON, or not readable: the same answer.
  }
  return "This file is not a template spec (.json).";
}

function NewColumns({ version }: { version: TemplateVersionOut }) {
  if (version.newColumns.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <ul className="grid gap-1">
      {version.newColumns.map((c) => (
        <li key={`${c.sheet}-${c.header}`}>
          {c.sheet}: {c.header}{" "}
          <span className="text-muted-foreground">{c.kept ? "(kept with the holding)" : "(not saved yet)"}</span>
        </li>
      ))}
    </ul>
  );
}

export function TemplateVersions() {
  const queryClient = useQueryClient();
  const input = useRef<HTMLInputElement>(null);
  const [problems, setProblems] = useState<string[]>([]);
  const [reading, setReading] = useState(false);
  const [action, setAction] = useState<PendingAction | null>(null);
  const query = useTemplateVersionsListVersions({ query: { meta: { silent: true } } });
  const add = useTemplateVersionsAddVersion({ mutation: { meta: { silent: true } } }); // shown on the page
  const change = useTemplateVersionsChangeVersion({ mutation: { meta: { silent: true } } });
  const rows = query.data?.data ?? [];
  const busy = reading || add.isPending || change.isPending;

  function failed(error: unknown) {
    const { message, errors } = toApiError(error);
    const details = errors.flatMap((e) => (e.code === "SPEC_INVALID" && e.detail ? [e.detail] : []));
    setProblems(details.length > 0 ? details : [message]);
    void query.refetch(); // someone else may have changed the versions
  }

  async function choose(file: File | undefined) {
    if (input.current) input.current.value = ""; // the same file can be chosen again
    if (!file) return;
    setProblems([]);
    setReading(true);
    try {
      const spec = await readSpec(file);
      if (typeof spec === "string") {
        setProblems([spec]);
        return;
      }
      const done = await add.mutateAsync({ data: { spec } });
      queryClient.setQueryData(getTemplateVersionsListVersionsQueryKey(), done);
      toast.success(done.message);
    } catch (error) {
      failed(error);
    } finally {
      setReading(false);
    }
  }

  async function save(version: TemplateVersionOut, data: TemplateVersionChange) {
    setProblems([]);
    try {
      const done = await change.mutateAsync({ versionId: version.id, data });
      queryClient.setQueryData(getTemplateVersionsListVersionsQueryKey(), done);
      toast.success(done.message);
    } catch (error) {
      failed(error);
    }
    setAction(null);
  }

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="grid gap-1">
          <h1 className="text-2xl font-semibold">Templates</h1>
          <p className="max-w-3xl text-sm text-muted-foreground">
            Downloads use the current version. A file made with another version can be uploaded while that version is
            accepted. A new version may only add optional columns at the end of a sheet. A larger change comes with a
            release of IntelBook.
          </p>
        </div>
        <Button onClick={() => input.current?.click()} disabled={busy || !query.isSuccess}>
          {reading || add.isPending ? "Adding…" : "Add version"}
        </Button>
        <input
          ref={input}
          type="file"
          accept=".json,application/json"
          className="hidden"
          aria-label="Choose the template spec file"
          onChange={(e) => void choose(e.target.files?.[0])}
        />
      </div>

      {problems.length > 0 ? (
        <div role="alert" className="text-sm text-destructive">
          {problems.length === 1 ? (
            problems[0]
          ) : (
            <ul className="list-disc pl-5">
              {problems.map((p, i) => (<li key={i}>{p}</li>))}
            </ul>
          )}
        </div>
      ) : null}

      {query.isLoading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading template versions…</p>
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">The template versions could not be loaded.</p>
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                <th scope="col" className={TH}>Version</th>
                <th scope="col" className={TH}>Uploads</th>
                <th scope="col" className={TH}>Columns IntelBook does not use yet</th>
                <th scope="col" className={TH}>Added</th>
                <th scope="col" className={TH}>Made current</th>
                <th scope="col" className={TH}><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {rows.map((v) => (
                <tr key={v.id} className="border-b last:border-0">
                  <td className={`${TD} font-medium whitespace-nowrap`}>
                    {v.version} {v.isCurrent ? <Badge variant="secondary">Current</Badge> : null}
                  </td>
                  <td className={`${TD} whitespace-nowrap`}>{v.acceptedForUpload ? "Accepted" : "Not accepted"}</td>
                  <td className={TD}><NewColumns version={v} /></td>
                  <td className={`${TD} whitespace-nowrap tabular-nums`}>
                    {formatDateTime(v.createdAt)}
                    <span className="block text-muted-foreground">
                      {v.fromRelease ? "With IntelBook" : (v.createdByName ?? "—")}
                    </span>
                  </td>
                  <td className={`${TD} whitespace-nowrap tabular-nums`}>
                    {v.activatedAt ? formatDateTime(v.activatedAt) : "—"}
                  </td>
                  <td className={`${TD} text-right whitespace-nowrap`}>
                    {v.isCurrent ? null : (
                      <div className="flex justify-end gap-2">
                        <Button variant="outline" size="sm" disabled={busy} aria-label={`Make ${v.version} current`}
                          onClick={() => setAction({
                            label: "Make current",
                            title: `Make ${v.version} the current version?`,
                            body: "Every new download uses it from now on. Files already downloaded can still be uploaded while their version is accepted.",
                            run: () => void save(v, { isCurrent: true }),
                          })}>
                          Make current
                        </Button>
                        {v.acceptedForUpload ? (
                          <Button variant="outline" size="sm" disabled={busy} aria-label={`Stop accepting ${v.version}`}
                            onClick={() => setAction({
                              label: "Stop accepting",
                              title: `Stop accepting ${v.version}?`,
                              body: "Files made with it are refused, also uploads that are reviewed but not committed. You can accept it again later.",
                              run: () => void save(v, { acceptedForUpload: false }),
                            })}>
                            Stop accepting
                          </Button>
                        ) : (
                          <Button variant="outline" size="sm" disabled={busy} aria-label={`Accept ${v.version}`}
                            onClick={() => void save(v, { acceptedForUpload: true })}>
                            Accept
                          </Button>
                        )}
                      </div>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <ConfirmAction action={action} busy={change.isPending} onCancel={() => setAction(null)} />
    </div>
  );
}
