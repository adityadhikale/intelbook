"use client";

import { use } from "react";

import { ClientOverview } from "@/components/clients/ClientOverview";

// Client Overview (PLAN.md §15 screen 5).
export default function ClientOverviewPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <ClientOverview id={id} />;
}
