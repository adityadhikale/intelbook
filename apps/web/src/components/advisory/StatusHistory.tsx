"use client";

// Who moved a record to which status, and when (PLAN.md M7), newest first. Read from the audit
// log. The reason of a change is for Analysts and Admins: the API leaves it out for a Viewer.
import { History } from "lucide-react";
import { useState } from "react";

import {
  useBoardsActionItemHistory,
  useBoardsAllocationPlanHistory,
  useBoardsDataRequestHistory,
  useBoardsReviewNoteHistory,
} from "@/api/generated/intelbook";
import type { StatusEventOut } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import {
  ACTION_STATUS_LABEL, LINE_STATUS_LABEL, PLAN_STATUS_LABEL, REQUEST_STATUS_LABEL, REVIEW_STATUS_LABEL, word,
} from "@/lib/advisory";
import { formatDate, formatDateTime } from "@/lib/format";
import { ASSET_CLASS_LABEL } from "@/lib/portfolio";

const KINDS = {
  review: { use: useBoardsReviewNoteHistory, labels: REVIEW_STATUS_LABEL },
  action: { use: useBoardsActionItemHistory, labels: ACTION_STATUS_LABEL },
  request: { use: useBoardsDataRequestHistory, labels: REQUEST_STATUS_LABEL },
  plan: { use: useBoardsAllocationPlanHistory, labels: PLAN_STATUS_LABEL },
} as const;
export type HistoryKind = keyof typeof KINDS;

const EVENT: Record<string, string> = { create: "Added", delete: "Archived", restore: "Brought back" };

function what(e: StatusEventOut, labels: Record<string, string>): string {
  const first = EVENT[e.event];
  if (e.toStatus && e.fromStatus && e.fromStatus !== e.toStatus) {
    return `${first ? `${first}: ` : ""}${word(labels, e.fromStatus)} → ${word(labels, e.toStatus)}`;
  }
  if (first) return e.toStatus ? `${first} as ${word(labels, e.toStatus)}` : first;
  return e.lines.length > 0 ? "Lines moved" : "Changed";
}

function HistoryDialog({ kind, clientId, id, name, onClose }: {
  kind: HistoryKind; clientId: string; id: string; name: string; onClose: () => void;
}) {
  const { use: useHistory, labels } = KINDS[kind];
  const q = useHistory(clientId, id, { query: { meta: { silent: true } } });
  const rows = q.data?.data ?? [];
  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Status history</DialogTitle>
          <DialogDescription>{name}</DialogDescription>
        </DialogHeader>
        {q.isLoading ? (
          <p className="text-sm text-muted-foreground" role="status">Loading…</p>
        ) : q.isError ? (
          <p className="text-sm text-destructive" role="alert">The history could not be loaded.</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">No status change is recorded.</p>
        ) : (
          <ol className="grid gap-3">
            {rows.map((e, i) => (
              <li key={`${e.at}-${i}`} className="grid gap-0.5 border-l-2 pl-3 text-sm">
                <span className="font-medium">
                  {what(e, labels)}
                  {e.version ? (
                    <span className="ml-2 text-xs font-normal text-muted-foreground">
                      version {e.version}{e.planDate ? ` of ${formatDate(e.planDate)}` : ""}
                    </span>
                  ) : null}
                </span>
                {e.lines.map((l, n) => (
                  <span key={n}>
                    {l.target ? (ASSET_CLASS_LABEL[l.target] ?? l.target) : "Line"}: {word(LINE_STATUS_LABEL, l.from)} → {word(LINE_STATUS_LABEL, l.to)}
                  </span>
                ))}
                <span className="text-xs text-muted-foreground">
                  {formatDateTime(e.at)} · {e.byName ?? "System"}{e.fromUpload ? " · by upload" : ""}
                </span>
                {e.reason ? <span className="text-xs text-muted-foreground">Reason: {e.reason}</span> : null}
              </li>
            ))}
          </ol>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function HistoryButton({ kind, clientId, id, name }: {
  kind: HistoryKind; clientId: string; id: string; name: string;
}) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <Button size="icon-sm" variant="ghost" aria-label={`History of ${name}`} onClick={() => setOpen(true)}>
        <History className="size-4" />
      </Button>
      {open ? <HistoryDialog kind={kind} clientId={clientId} id={id} name={name} onClose={() => setOpen(false)} /> : null}
    </>
  );
}
