"use client";

// A list of one kind of advisory record with add, edit and archive (PLAN.md §15 screen 9).
// Analyst and Admin write; a Viewer only reads.
import { Pencil, Plus, Trash2 } from "lucide-react";
import { useState, type ReactNode } from "react";

import { ArchiveDialog, RecordDialog, type FieldDef, type Values } from "@/components/advisory/RecordDialog";
import { Button } from "@/components/ui/button";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "px-3 py-2 text-sm align-top";

export interface Column<R> {
  head: string;
  cell: (row: R) => ReactNode;
  className?: string;
}

export function RecordTab<R extends { id: string }>({
  title, noun, empty, rows, loading, failed, canWrite, columns, fields, toValues, nameOf,
  onCreate, onUpdate, onArchive, history, board,
}: {
  title: string;
  /** "review note": used in buttons and dialog titles. */
  noun: string;
  empty: string;
  rows: R[];
  loading: boolean;
  failed: boolean;
  canWrite: boolean;
  columns: Column<R>[];
  fields: FieldDef[];
  toValues: (row: R) => Values;
  nameOf: (row: R) => string;
  onCreate: (payload: Record<string, string | null>) => Promise<void>;
  onUpdate: (id: string, payload: Record<string, string | null>, reason: string) => Promise<void>;
  onArchive: (id: string, reason: string) => Promise<void>;
  /** The button that shows a row's status history: for everyone who can read the row. */
  history?: (row: R) => ReactNode;
  /** Offers the same rows in columns by status; `actions` are the row's buttons. */
  board?: (rows: R[], actions: (row: R) => ReactNode) => ReactNode;
}) {
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<R | null>(null);
  const [archiving, setArchiving] = useState<R | null>(null);
  const [asBoard, setAsBoard] = useState(false);
  const actions = (row: R) => (
    <>
      {history?.(row)}
      {canWrite ? (
        <>
          <Button size="icon-sm" variant="ghost" aria-label={`Edit ${nameOf(row)}`} onClick={() => setEditing(row)}>
            <Pencil className="size-4" />
          </Button>
          <Button size="icon-sm" variant="ghost" aria-label={`Archive ${nameOf(row)}`} onClick={() => setArchiving(row)}>
            <Trash2 className="size-4" />
          </Button>
        </>
      ) : null}
    </>
  );

  return (
    <section aria-label={title} className="grid content-start gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-base font-semibold">
          {title}
          {rows.length > 0 ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{rows.length}</span>
          ) : null}
        </h2>
        <div className="flex items-center gap-3">
          {board ? (
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              <input type="checkbox" checked={asBoard} onChange={(e) => setAsBoard(e.target.checked)} />
              Show as a board
            </label>
          ) : null}
          {canWrite ? (
            <Button size="sm" variant="outline" onClick={() => setAdding(true)}>
              <Plus className="size-4" />
              Add {noun}
            </Button>
          ) : null}
        </div>
      </div>
      {loading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading…</p>
      ) : failed ? (
        <p className="text-sm text-destructive" role="alert">This list could not be loaded.</p>
      ) : rows.length === 0 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">{empty}</p>
      ) : board && asBoard ? (
        board(rows, actions)
      ) : (
        <div className="overflow-x-auto rounded-lg border">
          <table className="w-full border-collapse">
            <thead>
              <tr className="border-b bg-muted/60">
                {columns.map((c) => (
                  <th key={c.head} className={TH}>{c.head}</th>
                ))}
                {canWrite || history ? <th className={TH}><span className="sr-only">Actions</span></th> : null}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.id} className="border-b last:border-0">
                  {columns.map((c) => (
                    <td key={c.head} className={`${TD} ${c.className ?? ""}`}>{c.cell(row)}</td>
                  ))}
                  {canWrite || history ? <td className={`${TD} whitespace-nowrap`}>{actions(row)}</td> : null}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {adding ? (
        <RecordDialog
          title={`Add ${noun}`}
          fields={fields}
          onClose={() => setAdding(false)}
          onSubmit={async (payload) => {
            await onCreate(payload);
            setAdding(false);
          }}
        />
      ) : null}
      {editing ? (
        <RecordDialog
          title={`Edit ${noun}`}
          fields={fields}
          initial={toValues(editing)}
          onClose={() => setEditing(null)}
          onSubmit={async (payload, reason) => {
            await onUpdate(editing.id, payload, reason);
            setEditing(null);
          }}
        />
      ) : null}
      {archiving ? (
        <ArchiveDialog
          title={`Archive ${noun}`}
          onClose={() => setArchiving(null)}
          onConfirm={async (reason) => {
            await onArchive(archiving.id, reason);
            setArchiving(null);
          }}
        />
      ) : null}
    </section>
  );
}
