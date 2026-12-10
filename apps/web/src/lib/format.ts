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
