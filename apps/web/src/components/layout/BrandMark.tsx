export function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span
        aria-hidden
        className="flex size-8 items-center justify-center rounded-md bg-primary text-sm font-semibold text-primary-foreground"
      >
        IB
      </span>
      {compact ? null : <span className="text-lg font-semibold tracking-tight">IntelBook</span>}
    </div>
  );
}
