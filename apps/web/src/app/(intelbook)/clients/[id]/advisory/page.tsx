"use client";

import { use } from "react";

import { AdvisoryView } from "@/components/advisory/AdvisoryView";

// Client advisory (PLAN.md §15 screen 9).
export default function AdvisoryPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = use(params);
  return <AdvisoryView clientId={id} />;
}
