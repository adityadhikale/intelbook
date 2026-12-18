import { Badge } from "@/components/ui/badge";

const LABEL: Record<string, string> = {
  uploaded: "Waiting",
  processing: "Processing",
  review_required: "Ready for review",
  committing: "Committing",
  committed: "Committed",
  discarded: "Discarded",
  failed: "Failed",
};

export function UploadStatusBadge({ status }: { status: string }) {
  return (
    <Badge variant={status === "failed" ? "destructive" : "outline"} className="font-normal">
      {LABEL[status] ?? status}
    </Badge>
  );
}
