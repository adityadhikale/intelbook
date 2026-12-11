import type { ReactNode } from "react";

import { BrandMark } from "@/components/layout/BrandMark";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <main className="flex min-h-screen flex-col items-center justify-center gap-6 bg-muted/40 p-6">
      <BrandMark size="lg" />
      {children}
      <p className="text-xs text-muted-foreground">Crest · internal use only</p>
    </main>
  );
}
