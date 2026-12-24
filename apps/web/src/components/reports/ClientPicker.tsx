"use client";

// Find one client by name or Client ID. Used to choose a report's client and to filter the
// archive.
import { X } from "lucide-react";
import { useState } from "react";

import { useClientsListClients } from "@/api/generated/intelbook";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useDebounced } from "@/hooks/useDebounced";
import { toApiError } from "@/services/api";

export interface PickedClient {
  id: string;
  name: string;
  clientCode: string;
}

const SHOWN = 8;

export function ClientPicker({
  id,
  value,
  onChange,
  placeholder = "Name or Client ID",
}: {
  id: string;
  value: PickedClient | null;
  onChange: (client: PickedClient | null) => void;
  placeholder?: string;
}) {
  const [text, setText] = useState("");
  const typed = text.trim();
  const q = useDebounced(typed);
  const found = useClientsListClients(
    { q, page_size: SHOWN, sort: "name" },
    { query: { enabled: q !== "", meta: { silent: true } } },
  );
  const rows = found.data?.data ?? [];
  const more = Number(found.data?.meta?.total ?? 0) > rows.length;

  function pick(c: PickedClient) {
    setText("");
    onChange({ id: c.id, name: c.name, clientCode: c.clientCode });
  }

  if (value) {
    return (
      <div className="flex h-9 w-full min-w-0 items-center gap-1 rounded-md border pl-3">
        <span className="truncate text-sm">
          {value.name} <span className="text-muted-foreground tabular-nums">{value.clientCode}</span>
        </span>
        <Button type="button" size="icon-sm" variant="ghost" className="ml-auto" aria-label="Clear client" onClick={() => onChange(null)}>
          <X className="size-4" />
        </Button>
      </div>
    );
  }
  return (
    <div className="relative w-full">
      <Input id={id} value={text} placeholder={placeholder} autoComplete="off" maxLength={100}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter") return;
          e.preventDefault(); // not the form around it
          // Only a sole match: Enter must not guess whose report it is.
          if (typed && typed === q && !more && rows.length === 1) pick(rows[0]);
        }} />
      {typed ? (
        <div className="absolute inset-x-0 top-full z-20 mt-1 max-h-72 overflow-y-auto rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
          {typed !== q || found.isLoading ? (
            <p className="px-2 py-1.5 text-sm text-muted-foreground" role="status">Searching…</p>
          ) : found.isError ? (
            <p className="px-2 py-1.5 text-sm text-destructive" role="alert">{toApiError(found.error).message}</p>
          ) : rows.length === 0 ? (
            <p className="px-2 py-1.5 text-sm text-muted-foreground" role="status">No client matches.</p>
          ) : (
            <ul aria-label="Matching clients">
              {rows.map((c) => (
                <li key={c.id}>
                  <button
                    type="button"
                    className="flex w-full items-baseline gap-2 rounded-sm px-2 py-1.5 text-left text-sm outline-none hover:bg-accent focus-visible:bg-accent"
                    onClick={() => pick(c)}
                  >
                    <span className="truncate">{c.name}</span>
                    <span className="text-xs text-muted-foreground tabular-nums">{c.clientCode}</span>
                  </button>
                </li>
              ))}
              {more ? (
                <li className="px-2 py-1.5 text-xs text-muted-foreground">Type more to narrow the list.</li>
              ) : null}
            </ul>
          )}
        </div>
      ) : null}
    </div>
  );
}
