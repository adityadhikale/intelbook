// Display labels for holder fields (PLAN.md M2). Stored values are lowercase codes.

export const HOLDER_TYPE_LABEL: Record<string, string> = {
  individual: "Individual",
  huf: "HUF",
  company: "Company",
  trust: "Trust",
  llp: "LLP",
  partnership: "Partnership",
};

export const TAX_STATUS_LABEL: Record<string, string> = {
  resident: "Resident",
  nri: "NRI",
  huf: "HUF",
  company: "Company",
  trust: "Trust",
  other: "Other",
};

/** A PAN as typed: no spaces, upper case. */
export function cleanPan(value: string): string {
  return value.replace(/\s+/g, "").toUpperCase();
}

export const PAN_PATTERN = /^[A-Z]{5}[0-9]{4}[A-Z]$/;
export const HOLDER_CODE_PATTERN = /^[A-Z0-9-]{2,12}$/;

interface Warning {
  detail?: string;
}

/** Warnings that did not stop a save (meta.warnings), as plain sentences. */
export function warningsOf(meta: unknown): string[] {
  const list = (meta as { warnings?: Warning[] } | null | undefined)?.warnings ?? [];
  return list.map((w) => w.detail).filter((d): d is string => Boolean(d));
}
