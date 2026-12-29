"use client";

import { Suspense, use } from "react";

import { PerformanceView } from "@/components/performance/PerformanceView";

// Client performance (PLAN.md §15 screen 10).
export default function PerformancePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  // The as-of date lives in the address, which needs a Suspense boundary for the static build.
  return (
    <Suspense>
      <PerformanceView clientId={id} />
    </Suspense>
  );
}
