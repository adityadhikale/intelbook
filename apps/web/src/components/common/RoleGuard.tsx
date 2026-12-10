"use client";

import type { ReactNode } from "react";

import { usePermissions } from "@/hooks/usePermissions";

/** Shows `children` only with the permission. The API enforces the same rule on its own. */
export function RoleGuard({ permission, children }: { permission: string; children: ReactNode }) {
  const { can } = usePermissions();
  if (!can(permission)) {
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">No access</h1>
        <p className="text-sm text-muted-foreground">You do not have access to this page.</p>
      </div>
    );
  }
  return <>{children}</>;
}
