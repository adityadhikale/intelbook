"use client";

// Deciding the instrument for one line (PLAN.md §10.3): the matcher's best candidates, a search
// of the instrument master, or a new instrument. A decision is saved at once and takes effect
// when the checks are run again.
import { useState } from "react";

import { useQueryClient } from "@tanstack/react-query";
import { getUploadsListChangesQueryKey, useInstrumentsListInstruments, useUploadsDecideMatch } from "@/api/generated/intelbook";
import type { UploadChangeOut } from "@/api/generated/model";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { toApiError } from "@/services/api";

type Pick = { instrumentId: string; name: string; detail: string };

function candidatesOf(change: UploadChangeOut): Pick[] {
  const list = (change.candidates ?? []) as Record<string, string | null>[];
  return list.slice(0, 3).map((c) => ({
    instrumentId: String(c.instrumentId),
    name: String(c.name),
    detail: [c.isin, c.score ? `${Math.round(Number(c.score))}% match` : null].filter(Boolean).join(" · "),
  }));
}

function Search({ onPick }: { onPick: (p: Pick) => void }) {
  const [text, setText] = useState("");
  const q = text.trim();
  const found = useInstrumentsListInstruments(
    { q, page_size: 5 },
    { query: { enabled: q.length >= 2, meta: { silent: true } } },
  );
  const rows = q.length >= 2 ? (found.data?.data ?? []) : [];
  return (
    <div className="grid gap-1">
      <Input
        aria-label="Search the instrument master"
        placeholder="Name, ISIN or symbol"
        value={text}
        onChange={(e) => setText(e.target.value)}
        className="h-8"
      />
      {q.length >= 2 && !found.isLoading && rows.length === 0 ? (
        <span className="text-xs text-muted-foreground">No instrument found.</span>
      ) : null}
      {rows.map((r) => (
        <Button
          key={r.id}
          variant="outline"
          size="sm"
          className="h-auto justify-start py-1 text-left font-normal"
          onClick={() => onPick({ instrumentId: r.id, name: r.name, detail: r.isin ?? "" })}
        >
          Use {r.name}
          {r.isin ? <span className="ml-2 text-xs text-muted-foreground">{r.isin}</span> : null}
        </Button>
      ))}
    </div>
  );
}

export function MatchDecision({
  uploadId,
  change,
  onDecided,
}: {
  uploadId: string;
  change: UploadChangeOut;
  onDecided: () => void;
}) {
  const decide = useUploadsDecideMatch();
  const queryClient = useQueryClient();
  const [searching, setSearching] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const decision = change.decision;
  const waiting = Boolean(decision && !decision.applied);

  async function send(data: { action: "pick" | "create"; instrumentId?: string }, label: string) {
    try {
      await decide.mutateAsync({ uploadId, changeId: change.id, data });
      await queryClient.invalidateQueries({ queryKey: getUploadsListChangesQueryKey(uploadId) });
      setSaved(label);
      setSearching(false);
      onDecided();
    } catch {
      /* the error is shown below */
    }
  }

  if (waiting || saved) {
    const text = saved ?? (decision?.action === "create" ? "A new instrument will be created" : "Instrument chosen");
    return (
      <span className="mt-1 block text-xs">
        {text}. <span className="text-muted-foreground">Re-run the checks to apply it.</span>
      </span>
    );
  }
  if (decision?.applied) {
    return (
      <span className="mt-1 block text-xs text-muted-foreground">
        {decision.action === "create" ? "A new instrument will be created" : "Chosen by you"}
      </span>
    );
  }

  const suggested = change.matchMethod === "fuzzy" && change.matchedInstrumentId;
  const options = candidatesOf(change).filter((c) => c.instrumentId !== change.matchedInstrumentId);
  return (
    <div role="group" className="mt-1 grid gap-1 text-xs" aria-label={`Match row ${change.rowNumber ?? ""}`}>
      {suggested ? (
        <Button
          variant="outline"
          size="sm"
          className="justify-start font-normal"
          disabled={decide.isPending}
          onClick={() => void send({ action: "pick", instrumentId: change.matchedInstrumentId ?? undefined }, "Match confirmed")}
        >
          Confirm {change.instrumentName ?? "this match"}
        </Button>
      ) : null}
      {options.map((c) => (
        <Button
          key={c.instrumentId}
          variant="outline"
          size="sm"
          className="h-auto justify-start py-1 text-left font-normal"
          disabled={decide.isPending}
          onClick={() => void send({ action: "pick", instrumentId: c.instrumentId }, `${c.name} chosen`)}
        >
          Use {c.name}
          {c.detail ? <span className="ml-2 text-muted-foreground">{c.detail}</span> : null}
        </Button>
      ))}
      {searching ? (
        <Search onPick={(p) => void send({ action: "pick", instrumentId: p.instrumentId }, `${p.name} chosen`)} />
      ) : (
        <Button variant="ghost" size="sm" className="justify-start font-normal" onClick={() => setSearching(true)}>
          Search the instrument master
        </Button>
      )}
      <Button
        variant="ghost"
        size="sm"
        className="justify-start font-normal"
        disabled={decide.isPending}
        onClick={() => void send({ action: "create" }, "A new instrument will be created")}
      >
        Create a new instrument
      </Button>
      {decide.isError ? (
        <span role="alert" className="text-destructive">{toApiError(decide.error).message}</span>
      ) : null}
    </div>
  );
}
