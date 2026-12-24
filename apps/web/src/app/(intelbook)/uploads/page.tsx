"use client";

import { RoleGuard } from "@/components/common/RoleGuard";
import { UploadWizard } from "@/components/uploads/UploadWizard";

export default function UploadsPage() {
  return (
    <RoleGuard permission="edit_in_portal">
      <UploadWizard />
    </RoleGuard>
  );
}
