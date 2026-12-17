"use client";

import { use } from "react";

import { InstrumentOverview } from "@/components/instruments/InstrumentOverview";

export default function InstrumentPage({ params }: { params: Promise<{ instrumentId: string }> }) {
  const { instrumentId } = use(params);
  return <InstrumentOverview instrumentId={instrumentId} />;
}
