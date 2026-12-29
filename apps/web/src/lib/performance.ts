// Display of returns (PLAN.md §12, §15 screen 10). The API sends percentage points as strings.
import type { ReturnOut } from "@/api/generated/model";
import { formatDate, formatNumber } from "@/lib/format";

export const PERIOD_LABEL: Record<string, string> = {
  MTD: "Month to date",
  QTD: "Quarter to date",
  FYTD: "Financial year to date",
  YTD: "Year to date",
  "1M": "1 month",
  "3M": "3 months",
  "6M": "6 months",
  "1Y": "1 year",
  "3Y": "3 years (per year)",
  "5Y": "5 years (per year)",
  SI: "Since first holdings",
};

/** "FY2025-26" and "FY2025-26-Q1" read as they are, with a space before the quarter. */
export const periodLabel = (code: string): string => PERIOD_LABEL[code] ?? code.replace(/-Q(\d)$/, " Q$1");

export type Basis = "before" | "after";
export const BASES: { key: Basis; label: string }[] = [
  { key: "before", label: "Before CREST fee" },
  { key: "after", label: "After CREST fee" },
];

export const valueOn = (r: ReturnOut | undefined, basis: Basis): string | null | undefined =>
  basis === "after" ? r?.net : r?.value;

/** "+2.50%", "-1.20%" or a dash. */
export function returnText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (!Number.isFinite(n)) return "—";
  const shown = formatNumber(Math.abs(n), 2);
  if (shown === "0") return "0%";
  return `${n < 0 ? "-" : "+"}${shown}%`;
}

export const toneOf = (value: unknown): string => (Number(value) < 0 ? "text-destructive" : "");

/** What is ahead of the benchmark, in percentage points; null when either is missing. */
export function excess(value: unknown, benchmark: unknown): number | null {
  if (value === null || value === undefined || benchmark === null || benchmark === undefined) return null;
  const difference = Number(value) - Number(benchmark);
  return Number.isFinite(difference) ? difference : null;
}

/** What to say beside a figure: how much to trust it. */
export function cautions(r: ReturnOut): string[] {
  const out: string[] = [];
  if (r.value === null) return out;
  if (r.partial) out.push("Partial period");
  if (r.largeFlow) out.push("Large money movement");
  if (r.estimatedFlows) out.push("Money movement estimated");
  else if (r.quality === "estimated") out.push("Estimated");
  return out;
}

export const datesOf = (r: ReturnOut): string =>
  r.start && r.end ? `${formatDate(r.start)} to ${formatDate(r.end)}` : "Not enough data";
