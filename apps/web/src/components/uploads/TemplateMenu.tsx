"use client";

// Download template menu (PLAN.md M3, §9.5). With a client: blank, current data or next update.
// Without one: the blank template for a client not yet in IntelBook.
import { ChevronDown, Download } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { TEMPLATE_MODE_LABEL, downloadTemplate, type TemplateMode } from "@/lib/uploads";
import { toApiError } from "@/services/api";

export function TemplateMenu({
  clientId,
  variant = "outline",
}: {
  clientId?: string;
  variant?: "outline" | "default";
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const modes: TemplateMode[] = clientId ? ["blank", "current", "next"] : ["blank"];

  async function pick(mode: TemplateMode) {
    setBusy(true);
    setError(null);
    try {
      await downloadTemplate(mode, clientId);
    } catch (e) {
      setError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  }

  const button = (
    <Button variant={variant} disabled={busy} onClick={clientId ? undefined : () => void pick("blank")}>
      <Download className="size-4" />
      {busy ? "Preparing…" : clientId ? "Download template" : "Download blank template"}
      {clientId ? <ChevronDown className="size-4" /> : null}
    </Button>
  );

  return (
    <div className="grid gap-1">
      {clientId ? (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>{button}</DropdownMenuTrigger>
          <DropdownMenuContent align="end" className="w-60">
            {modes.map((mode) => (
              <DropdownMenuItem key={mode} onSelect={() => void pick(mode)}>
                {TEMPLATE_MODE_LABEL[mode]}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      ) : (
        button
      )}
      {error ? (
        <p role="alert" className="text-sm text-destructive">
          {error}
        </p>
      ) : null}
    </div>
  );
}
