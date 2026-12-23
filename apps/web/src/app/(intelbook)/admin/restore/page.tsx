"use client";

import { DeletedRecords } from "@/components/admin/DeletedRecords";
import { RoleGuard } from "@/components/common/RoleGuard";

export default function AdminRestorePage() {
  return (
    <RoleGuard permission="restore_items">
      <DeletedRecords />
    </RoleGuard>
  );
}
