"use client";

// Upload wizard, steps 1 and 2 (PLAN.md §19.6): get the template, then send the filled file.
// Step 3 (processing) is its own page so a reload keeps your place.
import { UploadCloud } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { useUploadsListUploads } from "@/api/generated/intelbook";
import { Steps } from "@/components/uploads/Steps";
import { TemplateMenu } from "@/components/uploads/TemplateMenu";
import { UploadStatusBadge } from "@/components/uploads/UploadStatusBadge";
import { Button } from "@/components/ui/button";
import { formatDateTime } from "@/lib/format";
import { fileProblem, submitUpload } from "@/lib/uploads";
import { cn } from "@/lib/utils";
import { toApiError } from "@/services/api";

const TH = "h-9 px-3 text-left text-xs font-medium whitespace-nowrap text-muted-foreground";
const TD = "h-10 px-3 py-2 text-sm whitespace-nowrap";

export function UploadWizard() {
  const router = useRouter();
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const [busy, setBusy] = useState(false);
  const recent = useUploadsListUploads({ page: 1, page_size: 10 });

  function choose(next: File | undefined) {
    if (!next) return;
    setFile(next);
    setProblem(fileProblem(next));
  }

  async function send() {
    if (!file || fileProblem(file)) return;
    setBusy(true);
    setProblem(null);
    try {
      const result = await submitUpload(file);
      router.push(`/uploads/${result.data.id}`);
    } catch (e) {
      setProblem(toApiError(e).message);
      setBusy(false);
    }
  }

  const rows = recent.data?.data ?? [];
  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <h1 className="text-2xl font-semibold">Upload</h1>
      <Steps current={1} />

      <section aria-labelledby="step-download" className="grid gap-3 rounded-lg border p-4">
        <h2 id="step-download" className="text-base font-semibold">1. Download</h2>
        <p className="text-sm text-muted-foreground">
          Fill in the IntelBook template, one workbook per client. A pre-filled file for an existing
          client is on that client&apos;s page. A client that is not in IntelBook yet starts from the
          blank template. Skip this step if you already have the file.
        </p>
        <div>
          <TemplateMenu />
        </div>
      </section>

      <section aria-labelledby="step-upload" className="grid gap-3 rounded-lg border p-4">
        <h2 id="step-upload" className="text-base font-semibold">2. Upload</h2>
        <div
          onDragOver={(e) => {
            e.preventDefault();
            setDragging(true);
          }}
          onDragLeave={() => setDragging(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragging(false);
            choose(e.dataTransfer.files[0]);
          }}
          className={cn(
            "grid justify-items-center gap-2 rounded-lg border border-dashed p-8 text-center",
            dragging && "bg-muted",
          )}
        >
          <UploadCloud className="size-6 text-muted-foreground" aria-hidden="true" />
          <p className="text-sm">Drag the .xlsx file here, or</p>
          <Button variant="outline" onClick={() => input.current?.click()} disabled={busy}>
            Choose a file
          </Button>
          <input
            ref={input}
            type="file"
            accept=".xlsx"
            className="sr-only"
            aria-label="Choose the .xlsx file"
            onChange={(e) => choose(e.target.files?.[0])}
          />
          <p className="text-xs text-muted-foreground">.xlsx only, up to 20,000 rows. Very large files are refused.</p>
        </div>
        {file ? (
          <p className="text-sm">
            <span className="font-medium">{file.name}</span>{" "}
            <span className="text-muted-foreground tabular-nums">({(file.size / 1024).toFixed(0)} KB)</span>
          </p>
        ) : null}
        {problem ? (
          <p role="alert" className="text-sm text-destructive">
            {problem}
          </p>
        ) : null}
        <div>
          <Button onClick={() => void send()} disabled={!file || Boolean(fileProblem(file)) || busy}>
            {busy ? "Uploading…" : "Upload file"}
          </Button>
        </div>
      </section>

      <section aria-labelledby="recent-uploads" className="grid gap-2">
        <h2 id="recent-uploads" className="text-base font-semibold">Recent uploads</h2>
        {rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">
            {recent.isLoading ? "Loading…" : "No uploads yet."}
          </p>
        ) : (
          <div className="overflow-x-auto rounded-lg border">
            <table className="w-full">
              <thead className="border-b bg-muted/40">
                <tr>
                  <th className={TH}>File</th>
                  <th className={TH}>Client</th>
                  <th className={TH}>Status</th>
                  <th className={TH}>Uploaded by</th>
                  <th className={TH}>Uploaded</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((u) => (
                  <tr key={u.id} className="border-b last:border-0">
                    <td className={TD}>
                      <Link href={`/uploads/${u.id}`} className="underline-offset-2 hover:underline">
                        {u.originalFilename ?? "Upload"}
                      </Link>
                    </td>
                    <td className={TD}>{u.clientCode ?? "—"}</td>
                    <td className={TD}><UploadStatusBadge status={u.status} /></td>
                    <td className={TD}>{u.uploadedBy}</td>
                    <td className={TD}>{formatDateTime(u.uploadedAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
