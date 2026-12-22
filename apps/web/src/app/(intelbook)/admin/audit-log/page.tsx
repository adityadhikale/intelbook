"use client";

import { AuditLog } from "@/components/admin/AuditLog";
import { RoleGuard } from "@/components/common/RoleGuard";

export default function AdminAuditLogPage() {
  return (
    <RoleGuard permission="view_audit_log">
      <AuditLog />
    </RoleGuard>
  );
}
