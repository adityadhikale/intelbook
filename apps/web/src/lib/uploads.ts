// Uploads and template downloads (PLAN.md §19.6). The generated client has no body for a raw
// file, so these two calls are written by hand on the same `api` instance (auth, refresh).
import type { EnvelopeUploadOut } from "@/api/generated/model";
import { API_PREFIX, api } from "@/services/api";

export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
export type TemplateMode = "blank" | "current" | "next";

export const TEMPLATE_MODE_LABEL: Record<TemplateMode, string> = {
  blank: "Blank template",
  current: "Pre-filled: current data",
  next: "Pre-filled: next update",
};

/**
 * Why a file cannot be sent, or null (E-001, E-002). 25 MB is the most the server can be set
 * to accept; a lower limit in Admin → Settings is applied by the server.
 */
export function fileProblem(file: File): string | null {
  if (!file.name.toLowerCase().endsWith(".xlsx")) {
    return "Only .xlsx files made from the IntelBook template can be uploaded.";
  }
  if (file.size > MAX_UPLOAD_BYTES) return "File is too large.";
  if (file.size === 0) return "This file is empty.";
  return null;
}

export function fileNameFrom(disposition: string | undefined, fallback: string): string {
  const match = /filename="?([^";]+)"?/i.exec(disposition ?? "");
  return match?.[1] ?? fallback;
}

export function saveBlob(blob: Blob, name: string): void {
  const href = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = href;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(href), 10_000);
}

/** Downloads a template to the user's computer. Throws an ApiError on failure. */
export async function downloadTemplate(mode: TemplateMode, clientId?: string): Promise<string> {
  const url = clientId ? `${API_PREFIX}/clients/${clientId}/template` : `${API_PREFIX}/template`;
  const response = await api.get<Blob>(url, {
    params: clientId ? { mode } : undefined,
    responseType: "blob",
    timeout: 120_000,
  });
  const name = fileNameFrom(response.headers["content-disposition"] as string | undefined, "IntelBook.xlsx");
  saveBlob(response.data, name);
  return name;
}

/** Downloads the uploaded file with its errors and warnings marked. Throws an ApiError on failure. */
export async function downloadErrorFile(uploadId: string): Promise<string> {
  const response = await api.get<Blob>(`${API_PREFIX}/uploads/${uploadId}/error-file`, {
    responseType: "blob",
    timeout: 120_000,
  });
  const name = fileNameFrom(response.headers["content-disposition"] as string | undefined, "problems marked.xlsx");
  saveBlob(response.data, name);
  return name;
}

/** Sends the file as the raw request body; the server answers at once. */
export async function submitUpload(file: File): Promise<EnvelopeUploadOut> {
  const response = await api.post<EnvelopeUploadOut>(`${API_PREFIX}/uploads`, file, {
    params: { filename: file.name },
    headers: { "Content-Type": "application/octet-stream" },
    timeout: 120_000,
  });
  return response.data;
}
