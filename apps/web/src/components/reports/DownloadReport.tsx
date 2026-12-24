"use client";

import { Download } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import type { ReportOut } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { formatDate } from "@/lib/format";
import { downloadReport, FORMAT_LABEL } from "@/lib/reports";
import { toApiError } from "@/services/api";

export function DownloadReport({ report }: { report: ReportOut }) {
  const [busy, setBusy] = useState(false);

  async function download() {
    setBusy(true);
    try {
      await downloadReport(report.id);
    } catch (e) {
      toast.error(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Button
      size="sm"
      variant="outline"
      disabled={busy}
      onClick={() => void download()}
      aria-label={`Download ${FORMAT_LABEL[report.format]}, ${report.clientCode}, ${formatDate(report.reportDate)}`}
    >
      <Download className="size-4" />
      {busy ? "Preparing…" : "Download"}
    </Button>
  );
}
