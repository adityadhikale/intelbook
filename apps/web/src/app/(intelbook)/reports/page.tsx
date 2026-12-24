"use client";

import { Suspense } from "react";

import { RoleGuard } from "@/components/common/RoleGuard";
import { ReportsArchive } from "@/components/reports/ReportsArchive";

export default function ReportsPage() {
  // The client filter lives in the address, which needs a Suspense boundary for the static build.
  return (
    <RoleGuard permission="generate_reports">
      <Suspense>
        <ReportsArchive />
      </Suspense>
    </RoleGuard>
  );
}
