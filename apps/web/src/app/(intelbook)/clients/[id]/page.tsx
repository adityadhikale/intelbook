"use client";

import { Suspense, use } from "react";

import { ClientOverview } from "@/components/clients/ClientOverview";

// Client Overview (PLAN.md §15 screen 5).
export default function ClientOverviewPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  // The as-of date lives in the address, which needs a Suspense boundary for the static build.
  return (
    <Suspense>
      <ClientOverview id={id} />
    </Suspense>
  );
}
