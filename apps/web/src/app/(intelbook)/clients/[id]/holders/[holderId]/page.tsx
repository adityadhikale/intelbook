"use client";

import { use } from "react";

import { HolderOverview } from "@/components/holders/HolderOverview";

export default function HolderPage({ params }: { params: Promise<{ id: string; holderId: string }> }) {
  const { id, holderId } = use(params);
  return <HolderOverview clientId={id} holderId={holderId} />;
}
