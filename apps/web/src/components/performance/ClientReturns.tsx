"use client";

// Returns against the benchmark and the value over time on the client overview (PLAN.md §15
// screen 5), with the estimated XIRR since the first holdings.
import Link from "next/link";

import { usePerformanceClientPerformance } from "@/api/generated/intelbook";
import { ReturnsTable } from "@/components/performance/ReturnsTable";
import { ValueChart } from "@/components/performance/ValueChart";
import { useAsOfDate } from "@/components/portfolio/AsOfDate";
import { datesOf, returnText, toneOf } from "@/lib/performance";

export function ClientReturns({ clientId }: { clientId: string }) {
  const [date] = useAsOfDate();
  const query = usePerformanceClientPerformance(clientId, date ? { date } : undefined, {
    query: {
      meta: { silent: true },
      refetchInterval: (q) => (q.state.data?.data.updating ? 5000 : false),
    },
  });
  const p = query.data?.data;
  if (!p) {
    return (
      <p className="text-sm text-muted-foreground" role="status">
        {query.isError ? "Returns could not be loaded." : "Loading returns…"}
      </p>
    );
  }
  const returns = p.rows.find((r) => r.level === "client")?.returns ?? [];
  if (returns.length === 0) return null;
  const since = returns.find((r) => r.period === "SI");
  return (
    <section aria-label="Returns" className="grid gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <p className="text-sm text-muted-foreground">
          XIRR since first holdings (estimated):{" "}
          <span className={`text-base font-semibold text-foreground ${toneOf(since?.xirr)}`} title={since ? datesOf(since) : undefined}>
            {returnText(since?.xirr)}
          </span>{" "}
          · against {p.benchmarkName ?? "no benchmark"}
        </p>
        <Link href={`/clients/${clientId}/performance`} className="text-sm underline underline-offset-2">
          Full performance
        </Link>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <ReturnsTable label="Client returns" returns={returns} />
        <ValueChart points={p.history} />
      </div>
    </section>
  );
}
