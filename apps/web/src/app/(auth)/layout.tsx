import type { ReactNode } from "react";

import { BrandMark } from "@/components/layout/BrandMark";

// Sign-in, invitation and reset pages: a white brand panel on the left (wide screens), the
// form on a light grey panel on the right. Sized to fit one screen without scrolling.
export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <main className="grid min-h-dvh bg-background lg:grid-cols-2">
      <section
        aria-label="IntelBook"
        className="hidden flex-col justify-center border-r px-14 py-10 lg:flex xl:px-20 2xl:px-32"
      >
        <BrandMark size="lg" />
        <p className="mt-4 text-xs font-medium tracking-[0.28em] text-muted-foreground uppercase">
          CREST Capital Management
        </p>
        <p className="mt-10 max-w-[28rem] text-[2.125rem] leading-[1.15] font-medium tracking-[-0.02em] text-balance text-foreground">
          Portfolio Data Platform
        </p>
        <p className="mt-4 max-w-[32rem] text-base leading-relaxed text-muted-foreground">
          Client holdings, uploads, reviews and reports in one secure workspace, with every
          change recorded.
        </p>
      </section>

      <div className="flex flex-col bg-neutral-50 px-6 py-6 sm:px-10">
        <div className="lg:hidden">
          <BrandMark />
        </div>
        <div className="mx-auto flex w-full max-w-[34rem] flex-1 flex-col justify-center py-6">
          {children}
        </div>
      </div>
    </main>
  );
}
