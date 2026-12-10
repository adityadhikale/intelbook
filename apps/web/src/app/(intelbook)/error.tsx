"use client";

import { Button } from "@/components/ui/button";

export default function SectionError({ reset }: { error: Error; reset: () => void }) {
  return (
    <div className="grid max-w-md gap-3" role="alert">
      <h1 className="text-lg font-semibold">Something went wrong on this page</h1>
      <p className="text-sm text-muted-foreground">
        Try again. If it keeps happening, tell an IntelBook Admin what you were doing.
      </p>
      <div>
        <Button onClick={reset}>Try again</Button>
      </div>
    </div>
  );
}
