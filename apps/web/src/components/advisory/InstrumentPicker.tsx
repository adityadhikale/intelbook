"use client";

// Finds an instrument by name, ISIN or symbol, for a client view or a firm view.
import { useState } from "react";

import { useInstrumentsListInstruments } from "@/api/generated/intelbook";
import { FieldControl } from "@/components/advisory/RecordDialog";

export function InstrumentPicker({ value, onChange, error }: {
  value: string; onChange: (id: string) => void; error?: string;
}) {
  const [search, setSearch] = useState("");
  const found = useInstrumentsListInstruments(
    { q: search.trim(), page_size: 20 },
    { query: { enabled: search.trim().length >= 2, meta: { silent: true } } },
  );
  const choices = (found.data?.data ?? []).map((i) => ({
    value: i.id, label: i.isin ? `${i.name} (${i.isin})` : i.name,
  }));
  return (
    <>
      <FieldControl
        field={{ key: "view-search", label: "Find instrument (name, ISIN or symbol)", kind: "text", wide: true }}
        value={search}
        // The list changes with the search, so a choice made before it no longer shows.
        onChange={(text) => { setSearch(text); onChange(""); }}
      />
      <FieldControl
        field={{ key: "instrumentId", label: "Instrument", kind: "select", required: true, wide: true, options: choices, blank: "Choose…" }}
        value={value} onChange={onChange} error={error}
      />
    </>
  );
}
