// The upload wizard's steps (PLAN.md §19.6). The last step is current once the file is committed.
import { cn } from "@/lib/utils";

const STEPS = ["Download", "Upload", "Processing", "Review", "Commit"];

export function Steps({ current }: { current: 1 | 2 | 3 | 4 | 5 }) {
  return (
    <ol className="flex flex-wrap gap-x-6 gap-y-2 text-sm" aria-label="Upload steps">
      {STEPS.map((name, i) => {
        const n = i + 1;
        return (
          <li
            key={name}
            aria-current={n === current ? "step" : undefined}
            className={cn("flex items-center gap-2", n === current ? "font-medium" : "text-muted-foreground")}
          >
            <span
              className={cn(
                "flex size-6 items-center justify-center rounded-full border text-xs tabular-nums",
                n === current && "border-foreground bg-foreground text-background",
                n < current && "border-foreground",
              )}
            >
              {n}
            </span>
            {name}
          </li>
        );
      })}
    </ol>
  );
}
