"use client";

import { use } from "react";

import { RoleGuard } from "@/components/common/RoleGuard";
import { UploadProgress } from "@/components/uploads/UploadProgress";

export default function UploadPage({ params }: { params: Promise<{ uploadId: string }> }) {
  const { uploadId } = use(params);
  return (
    <RoleGuard permission="edit_in_portal">
      <UploadProgress id={uploadId} />
    </RoleGuard>
  );
}
