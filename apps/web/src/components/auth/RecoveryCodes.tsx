"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";

/** The 10 recovery codes, shown once, with copy and download. */
export function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [saved, setSaved] = useState(false);
  const text = `IntelBook recovery codes\nEach code works once.\n\n${codes.join("\n")}\n`;

  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "intelbook-recovery-codes.txt";
    link.click();
    // Some browsers start the download after click() returns: free the URL a little later.
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    setSaved(true);
  };

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      toast.success("Recovery codes copied.");
      setSaved(true);
    } catch {
      toast.error("Could not copy. Use Download, or write the codes down.");
    }
  };

  return (
    <div className="grid gap-4">
      <p className="text-sm">
        Keep these codes somewhere safe. If you lose your phone, each code signs you in once
        instead of an authenticator code. They are not shown again.
      </p>
      <ul className="grid grid-cols-2 gap-2 rounded-md border bg-muted/40 p-4 font-mono text-sm" aria-label="Recovery codes">
        {codes.map((code) => (
          <li key={code}>{code}</li>
        ))}
      </ul>
      <div className="flex gap-2">
        <Button type="button" variant="outline" onClick={download}>
          Download
        </Button>
        <Button type="button" variant="outline" onClick={() => void copy()}>
          Copy
        </Button>
      </div>
      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} />
        I have saved my recovery codes
      </label>
      <Button type="button" size="lg" disabled={!saved} onClick={onDone}>
        Continue
      </Button>
    </div>
  );
}
