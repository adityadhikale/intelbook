import { crestFont } from "@/lib/fonts";
import { cn } from "@/lib/utils";

// Badge size and corner, badge letters, wordmark, gap. The corner stays about 28% of the side,
// as in the logo artwork.
const SIZES = {
  sm: ["size-8 rounded-[9px]", "text-[17px]", "text-[25px]", "gap-2.5"],
  lg: ["size-12 rounded-[14px]", "text-[26px]", "text-[38px]", "gap-3.5"],
} as const;

/**
 * The IntelBook logo: the "IB" badge and the "IntelBook" wordmark, in Maharlika and the brand
 * navy.
 */
export function BrandMark({ size = "sm" }: { size?: keyof typeof SIZES }) {
  const [badge, letters, name, gap] = SIZES[size];
  return (
    <span className={cn(crestFont.className, "inline-flex items-center leading-none", gap)}>
      <span
        aria-hidden="true"
        className={cn(
          "grid shrink-0 place-items-center pt-[0.08em]",
          badge,
          letters,
          "bg-brand text-brand-foreground",
        )}
      >
        IB
      </span>
      <span className={cn(name, "tracking-[-0.01em] text-brand-ink")}>
        IntelBook
      </span>
    </span>
  );
}
