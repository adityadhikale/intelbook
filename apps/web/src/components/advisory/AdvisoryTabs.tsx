"use client";

// The four ID-matched advisory lists as tabs (PLAN.md §15 screen 9): review notes, action
// plan, data requests and reconciliation notes. Each wraps the generated API calls around the
// generic list in RecordTab.
import { useQueryClient } from "@tanstack/react-query";

import {
  advisoryArchiveActionItem,
  advisoryArchiveDataRequest,
  advisoryArchiveReconciliationNote,
  advisoryArchiveReviewNote,
  advisoryCreateActionItem,
  advisoryCreateDataRequest,
  advisoryCreateReconciliationNote,
  advisoryCreateReviewNote,
  advisoryUpdateActionItem,
  advisoryUpdateDataRequest,
  advisoryUpdateReconciliationNote,
  advisoryUpdateReviewNote,
  getAdvisoryListActionItemsQueryKey,
  getBoardsActionItemHistoryQueryKey,
  getBoardsDataRequestHistoryQueryKey,
  getBoardsFirmActionItemsQueryKey,
  getBoardsFirmDataRequestsQueryKey,
  getBoardsReviewNoteHistoryQueryKey,
  getAdvisoryListDataRequestsQueryKey,
  getAdvisoryListReconciliationNotesQueryKey,
  getAdvisoryListReviewNotesQueryKey,
  useAccountsListAccounts,
  useAdvisoryListActionItems,
  useAdvisoryListDataRequests,
  useAdvisoryListReconciliationNotes,
  useAdvisoryListReviewNotes,
} from "@/api/generated/intelbook";
import type {
  ActionItemCreate, ActionItemUpdate, DataRequestCreate, DataRequestUpdate,
  ReconciliationNoteCreate, ReconciliationNoteUpdate, ReviewNoteCreate, ReviewNoteUpdate,
} from "@/api/generated/model";
import { RecordTab } from "@/components/advisory/RecordTab";
import { Due, StatusBoard } from "@/components/advisory/StatusBoard";
import { HistoryButton } from "@/components/advisory/StatusHistory";
import { todayInIndia } from "@/components/clients/NewClientDialog";
import { Badge } from "@/components/ui/badge";
import {
  ACTION_STATUS_LABEL, ACTION_STATUS_OPTIONS, PRIORITY_LABEL, PRIORITY_OPTIONS,
  REQUEST_STATUS_LABEL, REQUEST_STATUS_OPTIONS, REVIEW_STATUS_LABEL, REVIEW_STATUS_OPTIONS, word,
} from "@/lib/advisory";
import { formatDate } from "@/lib/format";

interface TabProps {
  clientId: string;
  canWrite: boolean;
}

const dash = (value: string | null | undefined) => value || "—";
const clip = (value: string | null | undefined, n = 140) =>
  !value ? "—" : value.length > n ? `${value.slice(0, n).trimEnd()}…` : value;
const text = (value: string | null | undefined) => value ?? "";

function Note({ children }: { children: string }) {
  return <span className="block max-w-md whitespace-normal text-muted-foreground">{children}</span>;
}

export function ReviewNotesTab({ clientId, canWrite }: TabProps) {
  const qc = useQueryClient();
  const q = useAdvisoryListReviewNotes(clientId, { query: { meta: { silent: true } } });
  const refresh = () => qc.invalidateQueries({ queryKey: getAdvisoryListReviewNotesQueryKey(clientId) });
  return (
    <RecordTab
      title="Review notes" noun="review note"
      empty="No review notes yet. Add what was discussed, what was seen and what CREST suggests."
      rows={q.data?.data ?? []} loading={q.isLoading} failed={q.isError} canWrite={canWrite}
      nameOf={(r) => r.theme}
      history={(r) => <HistoryButton kind="review" clientId={clientId} id={r.id} name={r.theme} />}
      columns={[
        { head: "Theme", cell: (r) => <span className="font-medium whitespace-normal">{r.theme}</span> },
        { head: "Status", cell: (r) => <Badge variant="outline" className="font-normal">{word(REVIEW_STATUS_LABEL, r.status)}</Badge> },
        { head: "Priority", cell: (r) => word(PRIORITY_LABEL, r.priority) },
        { head: "Meeting", cell: (r) => (r.meetingDate ? formatDate(r.meetingDate) : "—") },
        { head: "Next review", cell: (r) => (r.nextReviewDate ? formatDate(r.nextReviewDate) : "—") },
        { head: "Observation", cell: (r) => <Note>{clip(r.observation)}</Note> },
      ]}
      fields={[
        { key: "theme", label: "Theme", kind: "text", required: true, wide: true },
        { key: "status", label: "Status", kind: "select", required: true, options: REVIEW_STATUS_OPTIONS },
        { key: "priority", label: "Priority", kind: "select", options: PRIORITY_OPTIONS },
        { key: "meetingDate", label: "Meeting date", kind: "date" },
        { key: "nextReviewDate", label: "Next review date", kind: "date" },
        { key: "scope", label: "Scope", kind: "area" },
        { key: "observation", label: "Observation", kind: "area" },
        { key: "direction", label: "Suggested direction", kind: "area" },
      ]}
      toValues={(r) => ({
        theme: r.theme, status: r.status, priority: text(r.priority), meetingDate: text(r.meetingDate),
        nextReviewDate: text(r.nextReviewDate), scope: text(r.scope), observation: text(r.observation),
        direction: text(r.direction),
      })}
      onCreate={async (p) => {
        await advisoryCreateReviewNote(clientId, p as unknown as ReviewNoteCreate);
        await refresh();
      }}
      onUpdate={async (id, p, reason) => {
        await advisoryUpdateReviewNote(clientId, id, { ...p, reason } as unknown as ReviewNoteUpdate);
        await Promise.all([refresh(), qc.invalidateQueries({ queryKey: getBoardsReviewNoteHistoryQueryKey(clientId, id) })]);
      }}
      onArchive={async (id, reason) => {
        await advisoryArchiveReviewNote(clientId, id, { reason });
        await Promise.all([refresh(), qc.invalidateQueries({ queryKey: getAdvisoryListActionItemsQueryKey(clientId) })]);
      }}
    />
  );
}

export function ActionPlanTab({ clientId, canWrite }: TabProps) {
  const qc = useQueryClient();
  const q = useAdvisoryListActionItems(clientId, { query: { meta: { silent: true } } });
  const notes = useAdvisoryListReviewNotes(clientId, { query: { meta: { silent: true } } });
  // The board of all clients shows the same actions.
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: getAdvisoryListActionItemsQueryKey(clientId) }),
      qc.invalidateQueries({ queryKey: getBoardsFirmActionItemsQueryKey() }),
    ]);
  const themes = new Map((notes.data?.data ?? []).map((n) => [n.id, n.theme]));
  // The owner is free text in this form; a change replaces a user owner with that text.
  const owner = (p: Record<string, string | null>) =>
    "ownerText" in p ? { ...p, ownerUserId: null } : p;
  return (
    <RecordTab
      title="Action plan" noun="action"
      empty="No actions yet. Add what needs doing, who owns it and by when."
      rows={q.data?.data ?? []} loading={q.isLoading} failed={q.isError} canWrite={canWrite}
      nameOf={(r) => r.title}
      history={(r) => <HistoryButton kind="action" clientId={clientId} id={r.id} name={r.title} />}
      board={(rows, actions) => (
        <StatusBoard
          label="Actions by status" statuses={ACTION_STATUS_LABEL} rows={rows}
          card={(r) => {
            const open = r.status === "not_started" || r.status === "in_progress";
            return (
              <>
                <span className="font-medium">{r.title}</span>
                <span className="text-xs">
                  {r.dueDate ? (
                    <Due text={formatDate(r.dueDate)} overdue={open && r.dueDate < todayInIndia()} />
                  ) : (
                    <span className="text-muted-foreground">{r.timing ?? "No due date"}</span>
                  )}
                </span>
                <span className="text-xs text-muted-foreground">
                  {[r.ownerName, r.priority ? `${word(PRIORITY_LABEL, r.priority)} priority` : null].filter(Boolean).join(" · ") || "No owner"}
                </span>
                <span className="flex">{actions(r)}</span>
              </>
            );
          }}
        />
      )}
      columns={[
        { head: "Action", cell: (r) => <span className="font-medium whitespace-normal">{r.title}</span> },
        { head: "Status", cell: (r) => <Badge variant="outline" className="font-normal">{word(ACTION_STATUS_LABEL, r.status)}</Badge> },
        { head: "Priority", cell: (r) => word(PRIORITY_LABEL, r.priority) },
        { head: "Owner", cell: (r) => dash(r.ownerName) },
        { head: "Due", cell: (r) => (r.dueDate ? formatDate(r.dueDate) : dash(r.timing)) },
        { head: "Review note", cell: (r) => <Note>{r.reviewNoteId ? (themes.get(r.reviewNoteId) ?? "—") : "—"}</Note> },
      ]}
      fields={[
        { key: "title", label: "Action", kind: "text", required: true, wide: true },
        { key: "status", label: "Status", kind: "select", required: true, options: ACTION_STATUS_OPTIONS },
        { key: "priority", label: "Priority", kind: "select", options: PRIORITY_OPTIONS },
        { key: "ownerText", label: "Owner", kind: "text" },
        { key: "dueDate", label: "Due date", kind: "date" },
        { key: "timing", label: "Timing", kind: "text" },
        {
          key: "reviewNoteId", label: "Linked review note", kind: "select", blank: "None",
          options: (notes.data?.data ?? []).map((n) => ({ value: n.id, label: n.theme })),
        },
        { key: "detail", label: "Detail", kind: "area" },
      ]}
      toValues={(r) => ({
        title: r.title, status: r.status, priority: text(r.priority), ownerText: text(r.ownerName),
        dueDate: text(r.dueDate), timing: text(r.timing), reviewNoteId: text(r.reviewNoteId),
        detail: text(r.detail),
      })}
      onCreate={async (p) => {
        await advisoryCreateActionItem(clientId, owner(p) as unknown as ActionItemCreate);
        await refresh();
      }}
      onUpdate={async (id, p, reason) => {
        await advisoryUpdateActionItem(clientId, id, { ...owner(p), reason } as unknown as ActionItemUpdate);
        await Promise.all([refresh(), qc.invalidateQueries({ queryKey: getBoardsActionItemHistoryQueryKey(clientId, id) })]);
      }}
      onArchive={async (id, reason) => {
        await advisoryArchiveActionItem(clientId, id, { reason });
        await refresh();
      }}
    />
  );
}

export function DataRequestsTab({ clientId, canWrite }: TabProps) {
  const qc = useQueryClient();
  const q = useAdvisoryListDataRequests(clientId, { query: { meta: { silent: true } } });
  const refresh = () =>
    Promise.all([
      qc.invalidateQueries({ queryKey: getAdvisoryListDataRequestsQueryKey(clientId) }),
      qc.invalidateQueries({ queryKey: getBoardsFirmDataRequestsQueryKey() }),
    ]);
  return (
    <RecordTab
      title="Data requests" noun="request"
      empty="No data requests. Add what CREST still needs from the client."
      rows={q.data?.data ?? []} loading={q.isLoading} failed={q.isError} canWrite={canWrite}
      nameOf={(r) => r.item}
      history={(r) => <HistoryButton kind="request" clientId={clientId} id={r.id} name={r.item} />}
      columns={[
        { head: "Item", cell: (r) => <span className="font-medium whitespace-normal">{r.item}</span> },
        { head: "Status", cell: (r) => <Badge variant="outline" className="font-normal">{word(REQUEST_STATUS_LABEL, r.status)}</Badge> },
        { head: "Requested", cell: (r) => (r.requestedOn ? formatDate(r.requestedOn) : "—") },
        { head: "Due", cell: (r) => (r.dueDate ? formatDate(r.dueDate) : "—") },
        { head: "Resolved", cell: (r) => (r.resolvedOn ? formatDate(r.resolvedOn) : "—") },
      ]}
      fields={[
        { key: "item", label: "Item needed", kind: "text", required: true, wide: true },
        { key: "status", label: "Status", kind: "select", required: true, options: REQUEST_STATUS_OPTIONS },
        { key: "requestedOn", label: "Requested on", kind: "date" },
        { key: "dueDate", label: "Due date", kind: "date" },
        { key: "resolvedOn", label: "Resolved on", kind: "date" },
      ]}
      toValues={(r) => ({
        item: r.item, status: r.status, requestedOn: text(r.requestedOn), dueDate: text(r.dueDate),
        resolvedOn: text(r.resolvedOn),
      })}
      onCreate={async (p) => {
        await advisoryCreateDataRequest(clientId, p as unknown as DataRequestCreate);
        await refresh();
      }}
      onUpdate={async (id, p, reason) => {
        await advisoryUpdateDataRequest(clientId, id, { ...p, reason } as unknown as DataRequestUpdate);
        await Promise.all([refresh(), qc.invalidateQueries({ queryKey: getBoardsDataRequestHistoryQueryKey(clientId, id) })]);
      }}
      onArchive={async (id, reason) => {
        await advisoryArchiveDataRequest(clientId, id, { reason });
        await refresh();
      }}
    />
  );
}

export function ReconciliationTab({ clientId, canWrite }: TabProps) {
  const qc = useQueryClient();
  const q = useAdvisoryListReconciliationNotes(clientId, { query: { meta: { silent: true } } });
  const accounts = useAccountsListAccounts(clientId);
  const refresh = () => qc.invalidateQueries({ queryKey: getAdvisoryListReconciliationNotesQueryKey(clientId) });
  return (
    <RecordTab
      title="Reconciliation notes" noun="note"
      empty="No reconciliation notes. These are internal and never appear in a report."
      rows={q.data?.data ?? []} loading={q.isLoading} failed={q.isError} canWrite={canWrite}
      nameOf={(r) => r.topic}
      columns={[
        { head: "Topic", cell: (r) => <span className="font-medium whitespace-normal">{r.topic}</span> },
        { head: "Account", cell: (r) => dash(r.accountCode) },
        { head: "Type", cell: (r) => dash(r.discrepancyType) },
        { head: "Note", cell: (r) => <Note>{clip(r.note)}</Note> },
        { head: "Resolved", cell: (r) => (r.resolvedOn ? formatDate(r.resolvedOn) : "Open") },
      ]}
      fields={[
        { key: "topic", label: "Topic", kind: "text", required: true, wide: true },
        {
          key: "accountId", label: "Account", kind: "select", blank: "None",
          options: (accounts.data?.data ?? []).map((a) => ({ value: a.id, label: a.accountCode })),
        },
        { key: "relatedSheet", label: "Related sheet", kind: "text" },
        { key: "discrepancyType", label: "Type of discrepancy", kind: "text" },
        { key: "resolvedOn", label: "Resolved on", kind: "date" },
        { key: "note", label: "Note", kind: "area", required: true },
        { key: "resolution", label: "Resolution", kind: "area" },
      ]}
      toValues={(r) => ({
        topic: r.topic, accountId: text(r.accountId), relatedSheet: text(r.relatedSheet),
        discrepancyType: text(r.discrepancyType), resolvedOn: text(r.resolvedOn), note: r.note,
        resolution: text(r.resolution),
      })}
      onCreate={async (p) => {
        await advisoryCreateReconciliationNote(clientId, p as unknown as ReconciliationNoteCreate);
        await refresh();
      }}
      onUpdate={async (id, p, reason) => {
        await advisoryUpdateReconciliationNote(clientId, id, { ...p, reason } as unknown as ReconciliationNoteUpdate);
        await refresh();
      }}
      onArchive={async (id, reason) => {
        await advisoryArchiveReconciliationNote(clientId, id, { reason });
        await refresh();
      }}
    />
  );
}
