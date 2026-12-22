"use client";

import { SettingsAdmin } from "@/components/admin/SettingsAdmin";
import { RoleGuard } from "@/components/common/RoleGuard";

export default function AdminSettingsPage() {
  return (
    <RoleGuard permission="manage_settings">
      <SettingsAdmin />
    </RoleGuard>
  );
}
