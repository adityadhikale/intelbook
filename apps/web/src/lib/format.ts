// Display formats (PLAN.md §15, §19.7). Dates are DD-MMM-YYYY, in Indian time.

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const TIME_ZONE = "Asia/Kolkata";

function parts(value: string | Date): Record<string, string> | null {
  const date = typeof value === "string" ? new Date(value) : value;
  if (Number.isNaN(date.getTime())) return null;
  const formatted = new Intl.DateTimeFormat("en-GB", {
    timeZone: TIME_ZONE,
    year: "numeric",
    month: "numeric",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).formatToParts(date);
  return Object.fromEntries(formatted.map((p) => [p.type, p.value]));
}

/** 07-Mar-2026 */
export function formatDate(value: string | Date | null | undefined): string {
  if (!value) return "—";
  const p = parts(value);
  if (!p) return "—";
  return `${p.day}-${MONTHS[Number(p.month) - 1]}-${p.year}`;
}

/** 07-Mar-2026 14:05 */
export function formatDateTime(value: string | Date | null | undefined): string {
  if (!value) return "—";
  const p = parts(value);
  if (!p) return "—";
  return `${p.day}-${MONTHS[Number(p.month) - 1]}-${p.year} ${p.hour}:${p.minute}`;
}

/** 12,34,567.5 (Indian digit grouping). Accepts the strings the API sends for money. */
export function formatNumber(value: unknown, digits = 2): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(n)) return String(value);
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: digits }).format(n);
}

/** The change from `before` to `after`: "+1,200" and "+50.0%". Dashes when there is no before. */
export function formatChange(before: unknown, after: unknown): { amount: string; percent: string } {
  const b = before === null || before === undefined || before === "" ? NaN : Number(before);
  const a = after === null || after === undefined || after === "" ? NaN : Number(after);
  if (!Number.isFinite(b) || !Number.isFinite(a)) return { amount: "—", percent: "—" };
  const delta = a - b;
  const sign = delta > 0 ? "+" : "";
  const shown = formatNumber(delta);
  const amount = shown === "-0" ? "0" : `${sign}${shown}`; // a change too small to show is no change
  if (b === 0) return { amount, percent: "—" };
  return { amount, percent: `${sign}${((delta / Math.abs(b)) * 100).toFixed(1)}%` };
}
