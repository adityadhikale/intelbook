"use client";

import { use } from "react";

import { UploadProgress } from "@/components/uploads/UploadProgress";

export default function UploadPage({ params }: { params: Promise<{ uploadId: string }> }) {
  const { uploadId } = use(params);
  return <UploadProgress id={uploadId} />;
}
