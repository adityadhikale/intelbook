"use client";

// Advisory at a glance on the client overview (PLAN.md §15 screen 5): how far the active plans
// have got, and what is still open.
import Link from "next/link";

import {
  useAdvisoryListActionItems, useAdvisoryListDataRequests, useBoardsActivePlansVsActual,
} from "@/api/generated/intelbook";
import { targetName } from "@/components/advisory/PlanActual";
import { Due } from "@/components/advisory/StatusBoard";
import { useAsOfDate } from "@/components/portfolio/AsOfDate";
import { todayInIndia } from "@/components/clients/NewClientDialog";
import { PLAN_STATE_LABEL, word } from "@/lib/advisory";
import { formatDate } from "@/lib/format";

const SHOWN = 4;

function Box({ title, count, href, loading, failed, empty, children }: {
  title: string; count?: string; href: string; loading: boolean; failed: boolean; empty: string | null; children: React.ReactNode;
}) {
  return (
    <section aria-label={title} className="grid content-start gap-2 rounded-lg border p-4">
      <div className="flex items-baseline justify-between gap-2">
        <h2 className="text-sm font-semibold">
          {title}
          {count ? <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{count}</span> : null}
        </h2>
        <Link href={href} aria-label={`Open ${title.toLowerCase()}`} className="text-xs underline underline-offset-2">Open</Link>
      </div>
      {loading ? (
        <p className="text-sm text-muted-foreground" role="status">Loading…</p>
      ) : failed ? (
        <p className="text-sm text-muted-foreground">Could not be loaded.</p>
      ) : empty ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        children
      )}
    </section>
  );
}

const More = ({ n }: { n: number }) =>
  n > 0 ? <li className="text-xs text-muted-foreground">and {n} more</li> : null;

export function ClientAdvisory({ clientId }: { clientId: string }) {
  const [date] = useAsOfDate();
  const silent = { query: { meta: { silent: true } } };
  const plans = useBoardsActivePlansVsActual(clientId, date ? { date } : undefined, silent);
  const actions = useAdvisoryListActionItems(clientId, silent);
  const requests = useAdvisoryListDataRequests(clientId, silent);
  const today = todayInIndia();
  const page = `/clients/${clientId}/advisory`;
  // The nearest due date first; those without one last.
  const byDue = <T extends { dueDate?: string | null }>(rows: T[]) =>
    [...rows].sort((a, b) => (a.dueDate ?? "9999").localeCompare(b.dueDate ?? "9999"));
  const open = byDue((actions.data?.data ?? []).filter((a) => a.status === "not_started" || a.status === "in_progress"));
  const asked = byDue((requests.data?.data ?? []).filter((r) => r.status === "open" || r.status === "pending_client"));
  const active = plans.data?.data ?? [];
  const due = (day: string | null | undefined, none: string) =>
    day ? <Due text={formatDate(day)} overdue={day < today} /> : <span className="text-muted-foreground">{none}</span>;

  return (
    <div className="grid gap-3 lg:grid-cols-3">
      <Box title="Plan against actual" href={`${page}?tab=plans`} loading={plans.isLoading} failed={plans.isError}
        empty={active.length === 0 ? "No active plan." : null}>
        <ul className="grid gap-3 text-sm">
          {date ? <li className="text-xs text-muted-foreground">As of {formatDate(date)}. The plan page compares with today.</li> : null}
          {active.map((p) => (
            <li key={p.planId} className="grid gap-1">
              <span className="font-medium">
                {p.planName}
                <span className="ml-2 text-xs font-normal text-muted-foreground">
                  {p.counts.reached} of {p.counts.lines} reached
                  {p.counts.over > 0 ? `, ${p.counts.over} over target` : ""}
                  {p.counts.overdue > 0 ? `, ${p.counts.overdue} overdue` : ""}
                </span>
              </span>
              {p.planDateAhead ? <span className="text-xs text-amber-700">Dated {formatDate(p.planDate)}: nothing counts as added yet.</span> : null}
              {p.lines.slice(0, SHOWN).map((l) => (
                <span key={l.lineId} className="flex justify-between gap-2 text-xs">
                  <span className="truncate">{targetName(l)}</span>
                  <span className={l.overdue ? "font-medium text-amber-700" : "text-muted-foreground"}>{word(PLAN_STATE_LABEL, l.state)}</span>
                </span>
              ))}
              {p.lines.length > SHOWN ? <span className="text-xs text-muted-foreground">and {p.lines.length - SHOWN} more</span> : null}
            </li>
          ))}
        </ul>
      </Box>
      <Box title="Open actions" count={open.length ? String(open.length) : undefined} href={`${page}?tab=actions`}
        loading={actions.isLoading} failed={actions.isError} empty={open.length === 0 ? "Nothing open." : null}>
        <ul className="grid gap-2 text-sm">
          {open.slice(0, SHOWN).map((a) => (
            <li key={a.id} className="grid">
              <span>{a.title}</span>
              <span className="text-xs">{due(a.dueDate, a.timing ?? "No due date")}</span>
            </li>
          ))}
          <More n={open.length - SHOWN} />
        </ul>
      </Box>
      <Box title="Data still needed" count={asked.length ? String(asked.length) : undefined} href={`${page}?tab=requests`}
        loading={requests.isLoading} failed={requests.isError} empty={asked.length === 0 ? "Nothing is awaited." : null}>
        <ul className="grid gap-2 text-sm">
          {asked.slice(0, SHOWN).map((r) => (
            <li key={r.id} className="grid">
              <span>{r.item}</span>
              <span className="text-xs">{due(r.dueDate, "No due date")}</span>
            </li>
          ))}
          <More n={asked.length - SHOWN} />
        </ul>
      </Box>
    </div>
  );
}
