import { crestFont } from "@/lib/fonts";
import { cn } from "@/lib/utils";

const SIZES = {
  // name, "by", CREST
  sm: ["text-[22px]", "text-[11px]", "text-[13px]"],
  lg: ["text-5xl", "text-[22px]", "text-[29px]"],
} as const;

/** The wordmark: "IntelBook" with "by CREST" under its right edge, all in Maharlika. */
export function BrandMark({ size = "sm" }: { size?: keyof typeof SIZES }) {
  const [name, by, crest] = SIZES[size];
  return (
    <span className={cn(crestFont.className, "inline-flex flex-col leading-none")}>
      <span className={name}>IntelBook</span>{" "}
      <span className="mt-1 flex items-baseline gap-1.5 self-end">
        <span className={cn(by, "text-muted-foreground")}>by</span>{" "}
        <span className={crest}>CREST</span>
      </span>
    </span>
  );
}