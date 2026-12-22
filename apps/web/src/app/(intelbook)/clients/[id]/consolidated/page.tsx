"use client";

import { Suspense, use } from "react";

import { ConsolidatedView } from "@/components/portfolio/ConsolidatedView";

// Consolidated holdings (PLAN.md §15 screen 8).
export default function ConsolidatedPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  // The as-of date lives in the address, which needs a Suspense boundary for the static build.
  return (
    <Suspense>
      <ConsolidatedView clientId={id} />
    </Suspense>
  );
}
