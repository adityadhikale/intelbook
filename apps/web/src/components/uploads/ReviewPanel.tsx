"use client";

// The review screen's read-only half (PLAN.md §10.3): totals per account before and after, and
// the staged changes by sheet with the old value struck through next to the new one. Deciding,
// acknowledging and committing come with the commit (week 5).
import { useState } from "react";

import { useUploadsGetReview, useUploadsListChanges } from "@/api/generated/intelbook";
import type { UploadBatchOut, UploadChangeOut, UploadSheetCountsOut } from "@/api/generated/model";
import { OtherSheetTable } from "@/components/uploads/OtherSheetTable";
import { MatchDecision } from "@/components/uploads/MatchDecision";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatChange, formatDate, formatNumber } from "@/lib/format";

const KINDS = ["added", "updated", "removed", "missing", "unchanged"] as const;
type Kind = (typeof KINDS)[number];
const KIND_LABEL: Record<Kind, string> = {
  added: "Added",
  updated: "Updated",
  removed: "Removed",
  missing: "Missing",
  unchanged: "Unchanged",
};
// Quantities, costs and prices are kept to 8 places, money to 2: a change shows at that scale.
const FIELDS: { key: string; label: string; digits: number }[] = [
  { key: "quantity", label: "Quantity", digits: 8 },
  { key: "avg_cost", label: "Avg cost", digits: 8 },
  { key: "price", label: "Price", digits: 8 },
  { key: "invested", label: "Invested", digits: 2 },
  { key: "market_value", label: "Value", digits: 2 },
];
const SHOWN = new Set(FIELDS.map((f) => f.key));
const OTHER_LABEL: Record<string, string> = { fx_rate: "FX rate", currency: "Currency", is_advised: "Advised", notes: "Notes", source_text: "Source", realised_pnl_reported: "Realised P&L" };
const PAGE_SIZE = 100;

function pnl(value: string | null | undefined, invested: string | null | undefined): number | null {
  if (value === null || value === undefined || invested === null || invested === undefined) return null;
  return Number(value) - Number(invested);
}

function Totals({ batches }: { batches: UploadBatchOut[] }) {
  if (batches.length === 0) return null;
  return (
    <section aria-label="Totals per account" className="grid gap-2">
      <h2 className="text-base font-semibold">Totals per account</h2>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Account</TableHead>
              <TableHead>As of</TableHead>
              <TableHead className="text-right">Invested (before → after)</TableHead>
              <TableHead className="text-right">Value (before → after)</TableHead>
              <TableHead className="text-right">P&amp;L (before → after)</TableHead>
              <TableHead className="text-right">Change in value</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {batches.map((b) => {
              const incomplete = b.rowsFailed > 0; // the "after" totals leave these rows out
              const change = incomplete ? { amount: "—", percent: "—" } : formatChange(b.valueBefore, b.valueAfter);
              const pnlBefore = pnl(b.valueBefore, b.investedBefore);
              const pnlAfter = pnl(b.valueAfter, b.investedAfter);
              return (
                <TableRow key={b.id}>
                  <TableCell>
                    <span className="font-medium">{b.accountCode ?? "—"}</span>
                    {b.accountLabel ? <span className="ml-2 text-muted-foreground">{b.accountLabel}</span> : null}
                    {incomplete ? (
                      <span className="block text-xs text-destructive">
                        {b.rowsFailed} {b.rowsFailed === 1 ? "row" : "rows"} could not be read: totals are incomplete
                      </span>
                    ) : null}
                  </TableCell>
                  <TableCell className="tabular-nums">{formatDate(b.asOfDate)}</TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatNumber(b.investedBefore)} → {formatNumber(b.investedAfter)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatNumber(b.valueBefore)} → {formatNumber(b.valueAfter)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {formatNumber(pnlBefore)} → {formatNumber(pnlAfter)}
                  </TableCell>
                  <TableCell className="text-right tabular-nums">
                    {change.amount} <span className="text-muted-foreground">({change.percent})</span>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
    </section>
  );
}

function Cell({ change, field, digits }: { change: UploadChangeOut; field: string; digits: number }) {
  const oldValue = change.oldValues?.[field];
  const newValue = change.newValues?.[field];
  // Amounts are in the line's own currency; say so when it is not rupees.
  const currency = String(change.newValues?.currency ?? change.oldValues?.currency ?? "INR");
  const money = field === "market_value" || field === "invested" || field === "price";
  const unit =
    money && currency !== "INR" ? <span className="ml-1 text-xs text-muted-foreground">{currency}</span> : null;
  if (change.changeType === "removed") {
    return (
      <span className="text-muted-foreground">
        {formatNumber(oldValue ?? newValue, digits)}
        {unit}
      </span>
    );
  }
  if (change.changeType === "updated" && change.changedFields.includes(field)) {
    return (
      <span>
        <del className="text-muted-foreground" title="Previous value">
          {formatNumber(oldValue, digits)}
        </del>{" "}
        <ins className="rounded bg-emerald-100 px-1 font-medium no-underline text-emerald-900" title="New value">
          {formatNumber(newValue, digits)}
        </ins>
        {unit}
      </span>
    );
  }
  return (
    <span>
      {formatNumber(newValue, digits)}
      {unit}
    </span>
  );
}

/** Changed fields that have no column of their own, so a row marked Updated always says why. */
function alsoChanged(change: UploadChangeOut): string | null {
  const parts = change.changedFields
    .filter((f) => !SHOWN.has(f))
    .map((f) => `${OTHER_LABEL[f] ?? f.replaceAll("_", " ")} ${String(change.oldValues?.[f] ?? "—")} → ${String(change.newValues?.[f] ?? "—")}`);
  return parts.length > 0 ? `also changed: ${parts.join(", ")}` : null;
}

function ChangeTable({
  uploadId,
  sheet,
  kind,
  onDecided,
}: {
  uploadId: string;
  sheet: string;
  kind: Kind | null;
  onDecided: () => void;
}) {
  const [page, setPage] = useState(1);
  const query = useUploadsListChanges(
    uploadId,
    { sheet, change_type: kind, page, page_size: PAGE_SIZE },
    { query: { meta: { silent: true } } },
  );
  const rows = query.data?.data ?? [];
  const total = Number(query.data?.meta?.total ?? rows.length);
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));

  if (query.isLoading) return <p role="status" className="text-sm text-muted-foreground">Loading changes…</p>;
  if (query.isError) return <p role="alert" className="text-sm text-destructive">The changes could not be loaded.</p>;
  if (rows.length === 0) return <p className="text-sm text-muted-foreground">Nothing to show here.</p>;
  const holdings = rows[0]?.entityType === "holding_line";
  return (
    <div className="grid gap-2">
      {holdings ? null : <OtherSheetTable uploadId={uploadId} rows={rows} />}
      {holdings ? (
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Row</TableHead>
              <TableHead>Instrument</TableHead>
              <TableHead>Account</TableHead>
              <TableHead>Change</TableHead>
              {FIELDS.map((f) => (
                <TableHead key={f.key} className="text-right">{f.label}</TableHead>
              ))}
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((c) => (
              <TableRow key={c.id}>
                <TableCell className="tabular-nums">{c.rowNumber ?? "—"}</TableCell>
                <TableCell>
                  {c.instrumentName ?? "—"}
                  {c.matchMethod === "fuzzy" ? (
                    <span className="ml-2 text-xs text-muted-foreground">suggested match</span>
                  ) : null}
                  {!c.matchedInstrumentId && c.changeType !== "removed" && !c.decision ? (
                    <span className="ml-2 text-xs text-muted-foreground">not matched yet</span>
                  ) : null}
                  {c.rowNumber !== null && c.changeType !== "removed" && (!c.matchedInstrumentId || c.matchMethod === "fuzzy" || c.decision) ? (
                    <MatchDecision uploadId={uploadId} change={c} onDecided={onDecided} />
                  ) : null}
                  {alsoChanged(c) ? <span className="block text-xs text-muted-foreground">{alsoChanged(c)}</span> : null}
                </TableCell>
                <TableCell>{c.accountCode ?? "—"}</TableCell>
                <TableCell>
                  <Badge variant="outline" className="font-normal">{KIND_LABEL[c.changeType as Kind] ?? c.changeType}</Badge>
                </TableCell>
                {FIELDS.map((f) => (
                  <TableCell key={f.key} className="text-right tabular-nums">
                    <Cell change={c} field={f.key} digits={f.digits} />
                  </TableCell>
                ))}
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
      ) : null}
      {pages > 1 ? (
        <div className="flex items-center gap-3 text-sm">
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>
            Previous
          </Button>
          <span className="tabular-nums">Page {page} of {pages}</span>
          <Button variant="outline" size="sm" disabled={page >= pages} onClick={() => setPage((p) => p + 1)}>
            Next
          </Button>
        </div>
      ) : null}
    </div>
  );
}

const tabId = (sheet: string) => `review-tab-${sheet.replace(/[^A-Za-z0-9]+/g, "-")}`;

function Changes({
  uploadId,
  sheets,
  onDecided,
}: {
  uploadId: string;
  sheets: UploadSheetCountsOut[];
  onDecided: () => void;
}) {
  const [sheet, setSheet] = useState<string | null>(null);
  const [kind, setKind] = useState<Kind | null>(null);
  const current = sheets.find((s) => s.sheetName === sheet) ?? sheets[0];
  if (!current) return null;
  const counts: Record<Kind, number> = {
    added: current.added,
    updated: current.updated,
    removed: current.removed,
    missing: current.missing,
    unchanged: current.unchanged,
  };
  return (
    <section aria-label="Changes by sheet" className="grid gap-3">
      <h2 className="text-base font-semibold">Changes by sheet</h2>
      <div
        role="tablist"
        aria-label="Sheets"
        className="flex flex-wrap gap-2"
        onKeyDown={(e) => {
          if (e.key !== "ArrowRight" && e.key !== "ArrowLeft") return;
          const at = sheets.findIndex((s) => s.sheetName === current.sheetName);
          const next = sheets[(at + (e.key === "ArrowRight" ? 1 : sheets.length - 1)) % sheets.length];
          setSheet(next.sheetName);
          setKind(null);
          document.getElementById(tabId(next.sheetName))?.focus();
        }}
      >
        {sheets.map((s) => {
          const selected = s.sheetName === current.sheetName;
          return (
            <button
              key={s.sheetName}
              id={tabId(s.sheetName)}
              role="tab"
              type="button"
              aria-selected={selected}
              aria-controls="review-panel"
              tabIndex={selected ? 0 : -1}
              onClick={() => {
                setSheet(s.sheetName);
                setKind(null);
              }}
              className={`rounded-md border px-3 py-1.5 text-sm ${selected ? "bg-primary text-primary-foreground" : "hover:bg-accent"}`}
            >
              {s.sheetName}{" "}
              <span className="tabular-nums opacity-80">({s.added + s.updated + s.removed + s.missing + s.unchanged})</span>
            </button>
          );
        })}
      </div>
      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by change">
        <Button variant={kind === null ? "secondary" : "ghost"} size="sm" aria-pressed={kind === null} onClick={() => setKind(null)}>
          All
        </Button>
        {KINDS.map((k) => (
          <Button
            key={k}
            variant={kind === k ? "secondary" : "ghost"}
            size="sm"
            aria-pressed={kind === k}
            disabled={counts[k] === 0}
            onClick={() => setKind(k)}
          >
            {KIND_LABEL[k]} <span className="ml-1 tabular-nums">{counts[k]}</span>
          </Button>
        ))}
      </div>
      <div role="tabpanel" id="review-panel" aria-labelledby={tabId(current.sheetName)}>
        <ChangeTable key={`${current.sheetName}:${kind ?? "all"}`} uploadId={uploadId} sheet={current.sheetName} kind={kind} onDecided={onDecided} />
      </div>
    </section>
  );
}

export function ReviewPanel({ uploadId, onDecided = () => {} }: { uploadId: string; onDecided?: () => void }) {
  const review = useUploadsGetReview(uploadId, { query: { meta: { silent: true } } });
  const data = review.data?.data;
  if (review.isLoading) return <p role="status" className="text-sm text-muted-foreground">Loading the review…</p>;
  if (review.isError || !data) {
    return (
      <p role="alert" className="text-sm text-destructive">
        The review could not be loaded. Refresh the page to try again.
      </p>
    );
  }
  return (
    <div className="grid gap-6">
      <Totals batches={data.batches} />
      {data.sheets.length > 0 ? (
        <Changes uploadId={uploadId} sheets={data.sheets} onDecided={onDecided} />
      ) : (
        <p className="text-sm text-muted-foreground">This file has no holdings to compare.</p>
      )}
    </div>
  );
}
