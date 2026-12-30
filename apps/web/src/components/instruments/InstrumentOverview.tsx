"use client";

// Instrument page: details, aliases, and for an Admin edit, verify, merge and alias upkeep
// (PLAN.md M6), with the firm view and who holds it.
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, BadgeCheck, GitMerge, Pencil, Plus, X } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import {
  getInstrumentsGetInstrumentQueryKey,
  instrumentsAddAlias,
  instrumentsDeleteAlias,
  instrumentsUpdateInstrument,
  useInstrumentsGetInstrument,
} from "@/api/generated/intelbook";
import { FormError } from "@/components/common/FormField";
import { InstrumentDialog } from "@/components/instruments/InstrumentDialog";
import { InstrumentHolders } from "@/components/instruments/InstrumentHolders";
import { MergeDialog } from "@/components/instruments/MergeDialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { usePermissions } from "@/hooks/usePermissions";
import { label } from "@/lib/clients";
import { formatDateTime } from "@/lib/format";
import {
  ALIAS_TYPE_LABEL,
  ASSET_CLASS_LABEL,
  INSTRUMENT_STATUS_LABEL,
  OPTION_LABEL,
  PLAN_LABEL,
  SOURCE_LABEL,
} from "@/lib/instruments";
import { toApiError } from "@/services/api";

function Detail({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="grid gap-0.5">
      <dt className="text-xs text-muted-foreground">{term}</dt>
      <dd className="text-sm">{children}</dd>
    </div>
  );
}

export function InstrumentOverview({ instrumentId }: { instrumentId: string }) {
  const { can } = usePermissions();
  const router = useRouter();
  const queryClient = useQueryClient();
  const query = useInstrumentsGetInstrument(instrumentId, { query: { meta: { silent: true } } });
  const [editing, setEditing] = useState(false);
  const [merging, setMerging] = useState(false);
  const [alias, setAlias] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const admin = can("manage_users");

  if (query.isLoading) {
    return <p className="text-sm text-muted-foreground" role="status">Loading instrument…</p>;
  }
  const i = query.data?.data;
  if (query.isError || !i) {
    const notFound = !query.isError || [404, 422].includes(toApiError(query.error).status);
    return (
      <div className="grid max-w-md gap-2" role="alert">
        <h1 className="text-lg font-semibold">{notFound ? "Instrument not found" : "Instrument could not be loaded"}</h1>
        <p className="text-sm text-muted-foreground">{notFound ? "It may have been deleted." : "Try again in a moment."}</p>
        <Link href="/instruments" className="text-sm underline">Back to instruments</Link>
      </div>
    );
  }

  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: getInstrumentsGetInstrumentQueryKey(i.id) });
    void queryClient.invalidateQueries({ queryKey: ["/api/v1/intelbook/instruments"] });
  };
  // One call at a time; a failure shows its message above the aliases.
  const run = async (action: () => Promise<{ message: string }>) => {
    setBusy(true);
    setError(null);
    try {
      toast.success((await action()).message);
      refresh();
    } catch (e) {
      setError(toApiError(e).message);
    } finally {
      setBusy(false);
    }
  };
  const merged = i.status === "merged";

  return (
    <div className="mx-auto grid w-full max-w-[1200px] gap-6">
      <div className="grid gap-3">
        <Link href="/instruments" className="flex w-fit items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
          <ArrowLeft className="size-4" />
          Instruments
        </Link>
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h1 className="text-2xl font-semibold">{i.name}</h1>
            <span className="text-muted-foreground">{label(ASSET_CLASS_LABEL, i.assetClass)}</span>
            <Badge variant={i.status === "active" ? "default" : "outline"} className="font-normal">
              {label(INSTRUMENT_STATUS_LABEL, i.status)}
            </Badge>
          </div>
          {admin && !merged ? (
            <div className="flex flex-wrap gap-2">
              {i.status === "unverified" ? (
                <Button
                  variant="outline"
                  disabled={busy}
                  onClick={() =>
                    void run(() => instrumentsUpdateInstrument(i.id, { status: "active" }, {
                      headers: { "Content-Type": "application/json", "If-Match": String(i.dataVersion) },
                    }))
                  }
                >
                  <BadgeCheck className="size-4" />
                  Verify
                </Button>
              ) : null}
              <Button variant="outline" onClick={() => setMerging(true)}>
                <GitMerge className="size-4" />
                Merge into…
              </Button>
              <Button variant="outline" onClick={() => setEditing(true)}>
                <Pencil className="size-4" />
                Edit instrument
              </Button>
            </div>
          ) : null}
        </div>
        {merged ? (
          <p className="rounded-lg border p-3 text-sm" role="status">
            This instrument was merged into{" "}
            <Link href={`/instruments/${i.mergedIntoId}`} className="font-medium underline">
              {i.mergedIntoName ?? "another instrument"}
            </Link>
            . Holdings and prices follow the instrument it was merged into.
          </p>
        ) : null}
      </div>

      <section aria-label="Instrument details" className="rounded-lg border p-4">
        <dl className="grid grid-cols-2 gap-4 md:grid-cols-4">
          <Detail term="ISIN"><span className="font-mono tabular-nums">{i.isin ?? "—"}</span></Detail>
          <Detail term="NSE symbol">{i.nseSymbol ?? "—"}</Detail>
          <Detail term="BSE code">{i.bseCode ?? "—"}</Detail>
          <Detail term="AMFI code">{i.amfiCode ?? "—"}</Detail>
          <Detail term="Ticker">{i.ticker ?? "—"}</Detail>
          <Detail term="Exchange">{i.exchange ?? "—"}</Detail>
          <Detail term="Country">{i.country}</Detail>
          <Detail term="Currency">{i.currency}</Detail>
          <Detail term="Sector">{i.sector ?? "—"}</Detail>
          <Detail term="CREST sector">{i.crestSector ?? "—"}</Detail>
          <Detail term="Sub-class">{i.subClass ?? "—"}</Detail>
          <Detail term="Short name">{i.shortName ?? "—"}</Detail>
          <Detail term="Fund category">{i.mfCategory ?? "—"}</Detail>
          <Detail term="Fund house">{i.fundHouse ?? "—"}</Detail>
          <Detail term="Plan / option">
            {i.plan || i.option ? [label(PLAN_LABEL, i.plan), label(OPTION_LABEL, i.option)].filter((v) => v !== "—").join(" · ") : "—"}
          </Detail>
          <Detail term="Expense ratio">{i.expenseRatio ? `${Number(i.expenseRatio)}%` : "—"}</Detail>
          <Detail term="Source">{label(SOURCE_LABEL, i.source)}</Detail>
          <Detail term="Verified">{i.verifiedAt ? formatDateTime(i.verifiedAt) : "—"}</Detail>
          <Detail term="Created">{formatDateTime(i.createdAt)}</Detail>
          <Detail term="Last updated">{formatDateTime(i.updatedAt ?? i.createdAt)}</Detail>
        </dl>
      </section>

      {can("view_client_data") ? <InstrumentHolders instrumentId={i.mergedIntoId ?? i.id} /> : null}

      <section className="grid gap-2" aria-label="Aliases">
        <h2 className="text-base font-semibold">
          Aliases
          {i.aliases.length > 0 ? (
            <span className="ml-2 text-xs font-normal text-muted-foreground tabular-nums">{i.aliases.length}</span>
          ) : null}
        </h2>
        <p className="text-sm text-muted-foreground">
          Other spellings of this name. An uploaded name that matches one finds this instrument.
        </p>
        <FormError message={error} />
        {i.aliases.length === 0 ? (
          <p className="rounded-lg border border-dashed p-6 text-sm text-muted-foreground">No aliases yet.</p>
        ) : (
          <ul className="flex flex-wrap gap-2">
            {i.aliases.map((a) => (
              <li key={a.id} className="flex items-center gap-1 rounded-md border px-2 py-1 text-sm">
                <span>{a.alias}</span>
                <span className="text-xs text-muted-foreground">{label(ALIAS_TYPE_LABEL, a.aliasType)}</span>
                {admin && !merged ? (
                  <button
                    type="button"
                    aria-label={`Remove alias ${a.alias}`}
                    disabled={busy}
                    className="rounded p-0.5 text-muted-foreground hover:text-foreground"
                    onClick={() => void run(() => instrumentsDeleteAlias(i.id, a.id))}
                  >
                    <X className="size-3.5" />
                  </button>
                ) : null}
              </li>
            ))}
          </ul>
        )}
        {admin && !merged ? (
          <form
            className="flex max-w-md items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              const text = alias.trim();
              if (!text) return;
              void run(async () => {
                const r = await instrumentsAddAlias(i.id, { alias: text, aliasType: "name" });
                setAlias("");
                return r;
              });
            }}
          >
            <Input aria-label="New alias" placeholder="Another spelling of the name" value={alias}
              onChange={(e) => setAlias(e.target.value)} autoComplete="off" />
            <Button type="submit" size="sm" variant="outline" disabled={busy || !alias.trim()}>
              <Plus className="size-4" />
              Add alias
            </Button>
          </form>
        ) : null}
      </section>

      {admin ? (
        <>
          <InstrumentDialog open={editing} onOpenChange={setEditing} instrument={i} />
          <MergeDialog
            open={merging}
            onOpenChange={setMerging}
            instrument={i}
            onMerged={(kept) => router.push(`/instruments/${kept.id}`)}
          />
        </>
      ) : null}
    </div>
  );
}
