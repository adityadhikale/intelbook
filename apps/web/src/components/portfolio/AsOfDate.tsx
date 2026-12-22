"use client";

// The "as of" date of a valuation, kept in the address (?date=YYYY-MM-DD) so a link keeps the
// view. No date means today, in Indian time (the API decides).
import { usePathname, useRouter, useSearchParams } from "next/navigation";

import { Button } from "@/components/ui/button";
import { validDate } from "@/lib/portfolio";

export function useAsOfDate(): [string | undefined, (value: string) => void] {
  const router = useRouter();
  const path = usePathname();
  const params = useSearchParams();
  const date = validDate(params.get("date"));
  const set = (value: string) => {
    const next = new URLSearchParams(params.toString());
    if (validDate(value)) next.set("date", value);
    else next.delete("date");
    const qs = next.toString();
    router.replace(qs ? `${path}?${qs}` : path);
  };
  return [date, set];
}

export function AsOfDate() {
  const [date, setDate] = useAsOfDate();
  return (
    <div className="flex items-center gap-2">
      <label htmlFor="as-of-date" className="text-xs text-muted-foreground">As of</label>
      <input
        id="as-of-date"
        type="date"
        value={date ?? ""}
        onChange={(e) => setDate(e.target.value)}
        className="h-8 rounded-md border bg-background px-2 text-sm"
      />
      {date ? (
        <Button size="sm" variant="ghost" onClick={() => setDate("")}>Today</Button>
      ) : null}
    </div>
  );
}
