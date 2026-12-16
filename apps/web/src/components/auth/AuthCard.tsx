import type { ReactNode } from "react";

/**
 * The form card of the sign-in pages: a heading, an optional line under it, then the form.
 * Fields and buttons inside are drawn a little larger than in the app.
 */
export function AuthCard({
  title,
  description,
  children,
}: {
  title: string;
  description?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div
      className={[
        "w-full rounded-2xl border border-neutral-200 bg-card p-7 text-card-foreground shadow-[0_1px_2px_rgb(0_0_0/0.03)] sm:p-8",
        // Sign-in scale: taller fields and buttons.
        "[&_input:not([type=checkbox])]:h-10 [&_input:not([type=checkbox])]:rounded-lg",
        "[&_[data-slot=button][data-size=lg]]:h-11 [&_[data-slot=button][data-size=lg]]:rounded-lg",
      ].join(" ")}
    >
      <h1 className="text-2xl leading-tight font-semibold tracking-[-0.015em] text-balance">{title}</h1>
      {description ? <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{description}</p> : null}
      <div className="mt-6">{children}</div>
    </div>
  );
}
