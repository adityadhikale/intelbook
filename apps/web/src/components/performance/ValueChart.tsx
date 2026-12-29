"use client";

// Value and invested money over time (PLAN.md §15, §30.4).
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { HistoryPointOut } from "@/api/generated/model";
import { formatDate, formatNumber } from "@/lib/format";
import { rupees } from "@/lib/portfolio";

/** ₹1.2 Cr, ₹45 L or ₹900: short enough for an axis. */
export function shortRupees(n: number): string {
  if (Math.abs(n) >= 1e7) return `₹${formatNumber(n / 1e7, 2)} Cr`;
  if (Math.abs(n) >= 1e5) return `₹${formatNumber(n / 1e5, 2)} L`;
  return `₹${formatNumber(n, 0)}`;
}

export function ValueChart({ points, title = "Value over time" }: { points: HistoryPointOut[]; title?: string }) {
  const data = points.map((p) => ({
    date: p.date,
    value: Number(p.value),
    invested: p.invested === null ? null : Number(p.invested),
  }));
  const last = points[points.length - 1];
  return (
    <section aria-label={title} className="grid content-start gap-2">
      <h2 className="text-base font-semibold">{title}</h2>
      {points.length < 2 ? (
        <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">
          Not enough days with a value to draw a chart yet.
        </p>
      ) : (
        <div className="rounded-lg border p-3">
          <p className="sr-only">
            {`From ${formatDate(points[0].date)} to ${formatDate(last.date)}, the value went from ${rupees(points[0].value)} to ${rupees(last.value)}.`}
          </p>
          <div className="h-72" aria-hidden="true">
            <ResponsiveContainer width="100%" height="100%">
              <LineChart accessibilityLayer={false} data={data} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
                <CartesianGrid stroke="var(--border)" vertical={false} />
                <XAxis dataKey="date" tickFormatter={formatDate} tick={{ fontSize: 11 }} minTickGap={48} />
                <YAxis tickFormatter={shortRupees} tick={{ fontSize: 11 }} width={80} domain={["auto", "auto"]} />
                <Tooltip
                  formatter={(v) => rupees(v)}
                  labelFormatter={(d) => formatDate(String(d))}
                  contentStyle={{ fontSize: 12 }}
                />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Line name="Value" dataKey="value" stroke="var(--foreground)" strokeWidth={2} dot={false} isAnimationActive={false} />
                <Line name="Invested" dataKey="invested" stroke="var(--muted-foreground)" strokeDasharray="4 4" dot={false} isAnimationActive={false} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>
      )}
    </section>
  );
}
