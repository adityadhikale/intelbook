import type { BusinessLineOut } from "@/api/generated/model";
import { Badge } from "@/components/ui/badge";
import { businessLineText, CLIENT_STATUS_LABEL, label } from "@/lib/clients";

/** One outline badge per business line, e.g. "PMS · NRI". */
export function BusinessLineBadges({ lines }: { lines: BusinessLineOut[] }) {
  if (lines.length === 0) return <span className="text-muted-foreground">—</span>;
  return (
    <span className="flex flex-wrap gap-1.5">
      {lines.map((line) => (
        <Badge key={line.businessLine} variant="outline" className="font-normal whitespace-nowrap">
          {businessLineText(line)}
        </Badge>
      ))}
    </span>
  );
}

/** Status as text; active is filled, the rest are outlined. */
export function ClientStatusBadge({ status }: { status: string }) {
  return (
    <Badge variant={status === "active" ? "default" : "outline"} className="font-normal">
      {label(CLIENT_STATUS_LABEL, status)}
    </Badge>
  );
}

/**
 * The data-health dot (PLAN.md §15 screen 4): green when every account is up to date, amber
 * when some are stale, red for unverified instruments or a failed tie-out. Until holdings
 * exist there is nothing to judge, so it reads "No data".
 */
export function DataHealth() {
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-muted-foreground">
      <span aria-hidden="true" className="size-1.5 rounded-full bg-muted-foreground/50" />
      No data
    </span>
  );
}
