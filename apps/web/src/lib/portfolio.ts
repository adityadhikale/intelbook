// Display of valuation and consolidated figures (PLAN.md §12, §15). The API sends money and
// percentages as strings; they are only formatted here, never calculated on, except the share
// of a total shown next to a breakdown row.
import { formatNumber } from "@/lib/format";

const toNumber = (value: unknown): number => {
  if (value === null || value === undefined || value === "") return NaN;
  return Number(value);
};

/** ₹12,34,568 whole rupees, "-₹1,200" for a negative, a dash for nothing. */
export function rupees(value: unknown): string {
  const n = toNumber(value);
  if (!Number.isFinite(n)) return "—";
  const shown = formatNumber(Math.abs(n), 0);
  return `${n < 0 && shown !== "0" ? "-" : ""}₹${shown}`;
}

/** "+₹200" or "-₹140": a profit or loss. */
export function signedRupees(value: unknown): string {
  const n = toNumber(value);
  if (!Number.isFinite(n)) return "—";
  const text = rupees(value);
  return n > 0 && text !== "₹0" ? `+${text}` : text;
}

/** "11.63%" from percentage points; a dash for nothing. */
export function percent(value: unknown, digits = 2): string {
  const n = toNumber(value);
  if (!Number.isFinite(n)) return "—";
  const shown = formatNumber(n, digits);
  return `${shown === "-0" ? "0" : shown}%`; // a share too small to show is zero
}

/** The share of `part` in `whole` as percentage points, or null with nothing to divide by. */
export function shareOf(part: unknown, whole: unknown): number | null {
  const p = toNumber(part);
  const w = toNumber(whole);
  return Number.isFinite(p) && Number.isFinite(w) && w > 0 ? (p / w) * 100 : null;
}

export const DATE_PARAM = /^\d{4}-\d{2}-\d{2}$/;

/** A `?date=` value the API will accept, else nothing (so today). */
export function validDate(value: string | null): string | undefined {
  if (!value || !DATE_PARAM.test(value)) return undefined;
  const d = new Date(`${value}T00:00:00Z`);
  // 2026-02-30 has the right shape but is not a day.
  return !Number.isNaN(d.getTime()) && d.toISOString().startsWith(value) ? value : undefined;
}

/** True when a position carries no cost at all, so its P&L is unknown rather than zero. */
export function costUnknown(invested: unknown, linesWithoutCost: number): boolean {
  return linesWithoutCost > 0 && Number(invested) === 0;
}

export const ASSET_CLASS_LABEL: Record<string, string> = {
  equity: "Equity",
  unlisted_equity: "Unlisted equity",
  mutual_fund: "Mutual fund",
  etf: "ETF",
  reit: "REIT",
  invit: "InvIT",
  us_equity: "US equity",
  offshore_fund: "Offshore fund",
  aif: "AIF",
  bond: "Bond",
  fd: "FD",
  nps: "NPS",
  cash: "Cash",
  payable: "Payable",
  structured: "Structured",
  other: "Other",
};
