"use client";

// The client's newest reports, on the client page (PLAN.md M10).
import Link from "next/link";

import { useReportsClientReports } from "@/api/generated/intelbook";
import { ReportsTable } from "@/components/reports/ReportsTable";
import { listPoll } from "@/lib/reports";

const SHOWN = 5;

export function ClientReports({ clientId }: { clientId: string }) {
  const query = useReportsClientReports(
    clientId,
    { page_size: SHOWN },
    { query: { meta: { silent: true }, staleTime: 0, refetchInterval: (q) => listPoll(q.state.data?.data) } },
  );
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? 0);
  return (
    <section aria-label="Reports" className="grid gap-3">
      <div className="flex items-center justify-between gap-3">
        <h2 className="text-lg font-semibold">Reports</h2>
        {total > 0 ? (
          <Link href={`/reports?client=${clientId}`} className="text-sm underline">
            {total > SHOWN ? `All ${total.toLocaleString("en-IN")} reports` : "Open in Reports"}
          </Link>
        ) : null}
      </div>
      {query.data ? (
        rows.length > 0 ? (
          <ReportsTable rows={rows} />
        ) : (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
            No reports yet. Use Generate report at the top of this page.
          </p>
        )
      ) : query.isError ? (
        <p className="text-sm text-destructive" role="alert">The reports could not be loaded.</p>
      ) : (
        <p className="text-sm text-muted-foreground" role="status">Loading reports…</p>
      )}
    </section>
  );
}
