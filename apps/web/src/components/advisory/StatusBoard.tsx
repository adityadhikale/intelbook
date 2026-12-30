"use client";

// Records in one column per status (PLAN.md M7): the action board, for one client or all.
import type { ReactNode } from "react";

export function StatusBoard<R extends { id: string; status: string }>({
  label, statuses, rows, card,
}: {
  label: string;
  /** Status code to its name, in the order of the columns. */
  statuses: Record<string, string>;
  rows: R[];
  card: (row: R) => ReactNode;
}) {
  return (
    <div role="group" aria-label={label} className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      {Object.entries(statuses).map(([status, name]) => {
        const here = rows.filter((r) => r.status === status);
        return (
          <section key={status} aria-label={name} className="grid content-start gap-2 rounded-lg border bg-muted/30 p-2">
            <h3 className="px-1 text-xs font-medium text-muted-foreground">
              {name} <span className="tabular-nums">({here.length})</span>
            </h3>
            {here.map((r) => (
              <article key={r.id} className="grid gap-1 rounded-md border bg-background p-3 text-sm">{card(r)}</article>
            ))}
          </section>
        );
      })}
    </div>
  );
}

/** "Due 05-Jan-2026" in amber once the day has passed. */
export function Due({ text, overdue }: { text: string; overdue: boolean }) {
  return (
    <span className={overdue ? "font-medium text-amber-700" : "text-muted-foreground"}>
      {overdue ? `Overdue: ${text}` : text}
    </span>
  );
}
