"use client";

// "Create new client CCL-xxxxxx?" (PLAN.md §10.2 step 5). The Client sheet has no business
// lines, so the person chooses them here. Confirming makes the client from the Client sheet and
// runs the checks again against it. Not creating it means discarding the upload.
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useUploadsCreateNewClient } from "@/api/generated/intelbook";
import type { UploadBusinessLine } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { BUSINESS_LINE_LABEL, BUSINESS_LINES, CATEGORY_LABEL, LINE_CATEGORIES } from "@/lib/clients";
import { toApiError } from "@/services/api";

export function NewClientDecision({ uploadId }: { uploadId: string }) {
  const queryClient = useQueryClient();
  const create = useUploadsCreateNewClient({ mutation: { meta: { silent: true } } });
  const [lines, setLines] = useState<Record<string, string | null>>({});
  const [problem, setProblem] = useState<string | null>(null);

  function toggle(line: string, on: boolean) {
    setLines((prev) => {
      const next = { ...prev };
      if (on) next[line] = null;
      else delete next[line];
      return next;
    });
  }

  async function confirm() {
    const chosen = Object.keys(lines);
    if (chosen.length === 0) {
      setProblem("Choose at least one business line.");
      return;
    }
    const missing = chosen.find((l) => LINE_CATEGORIES[l].length > 0 && !lines[l]);
    if (missing) {
      setProblem(`Choose the ${BUSINESS_LINE_LABEL[missing]} category.`);
      return;
    }
    setProblem(null);
    const businessLines = chosen.map((l) => ({
      businessLine: l,
      category: LINE_CATEGORIES[l].length > 0 ? lines[l] : null,
    })) as UploadBusinessLine[];
    try {
      await create.mutateAsync({ uploadId, data: { businessLines } });
      await queryClient.invalidateQueries({
        predicate: (q) => String(q.queryKey[0]).includes("/uploads"),
      });
    } catch (err) {
      setProblem(toApiError(err).message);
    }
  }

  return (
    <fieldset className="grid gap-2 rounded-md border p-3" disabled={create.isPending}>
      <legend className="px-1 text-xs text-muted-foreground">
        Business lines of the new client (the Client sheet has none)
      </legend>
      <div className="flex flex-wrap gap-3">
        {BUSINESS_LINES.map((line) => (
          <div key={line} className="flex items-center gap-2 text-sm">
            <label className="flex items-center gap-2">
              <input
                type="checkbox"
                className="size-4 accent-primary"
                checked={line in lines}
                onChange={(e) => toggle(line, e.target.checked)}
              />
              {BUSINESS_LINE_LABEL[line]}
            </label>
            {LINE_CATEGORIES[line].length > 0 && line in lines ? (
              <select
                aria-label={`${BUSINESS_LINE_LABEL[line]} category`}
                className="h-8 rounded-md border bg-background px-2 text-sm"
                value={lines[line] ?? ""}
                onChange={(e) => setLines((prev) => ({ ...prev, [line]: e.target.value || null }))}
              >
                <option value="">Category</option>
                {LINE_CATEGORIES[line].map((c) => (
                  <option key={c} value={c}>{CATEGORY_LABEL[c]}</option>
                ))}
              </select>
            ) : null}
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" className="w-fit" onClick={() => void confirm()}>Create client</Button>
        <span className="text-xs text-muted-foreground">To keep it out of IntelBook, discard this upload instead.</span>
      </div>
      {problem ? <p role="alert" className="text-xs text-destructive">{problem}</p> : null}
    </fieldset>
  );
}
