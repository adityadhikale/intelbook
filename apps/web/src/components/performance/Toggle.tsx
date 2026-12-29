import { Button } from "@/components/ui/button";

/** A small set of choices where one is always pressed. */
export function Toggle<T extends string>({ name, options, value, onChange }: {
  name: string;
  options: readonly { key: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={name} className="flex gap-1 rounded-lg border p-1">
      {options.map((o) => (
        <Button key={o.key} size="sm" variant={o.key === value ? "default" : "ghost"}
          aria-pressed={o.key === value} onClick={() => onChange(o.key)}>
          {o.label}
        </Button>
      ))}
    </div>
  );
}
