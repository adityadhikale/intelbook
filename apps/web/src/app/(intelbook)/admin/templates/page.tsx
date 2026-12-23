"use client";

import { TemplateVersions } from "@/components/admin/TemplateVersions";
import { RoleGuard } from "@/components/common/RoleGuard";

export default function AdminTemplatesPage() {
  return (
    <RoleGuard permission="manage_templates">
      <TemplateVersions />
    </RoleGuard>
  );
}
