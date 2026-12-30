"use client";

import { Suspense } from "react";

import { FirmAdvisory } from "@/components/advisory/FirmAdvisory";
import { RoleGuard } from "@/components/common/RoleGuard";

// Advisory across all clients (PLAN.md M7): firm views, actions, data requests, concentration.
export default function AdvisoryPage() {
  // The open tab lives in the address, which needs a Suspense boundary for the static build.
  return (
    <RoleGuard permission="view_advisory">
      <Suspense>
        <FirmAdvisory />
      </Suspense>
    </RoleGuard>
  );
}
