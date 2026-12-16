// Display labels for client fields (PLAN.md v1.6 M2). Stored values are lowercase codes.
import type { BusinessLineOut } from "@/api/generated/model";

export const CLIENT_TYPE_LABEL: Record<string, string> = {
  family: "Family",
  individual: "Individual",
  corporate: "Corporate",
  trust: "Trust",
};

export const CLIENT_STATUS_LABEL: Record<string, string> = {
  prospect: "Prospect",
  active: "Active",
  paused: "Paused",
  closed: "Closed",
};

export const RISK_PROFILE_LABEL: Record<string, string> = {
  conservative: "Conservative",
  moderate: "Moderate",
  balanced: "Balanced",
  growth: "Growth",
  aggressive: "Aggressive",
};

export const BUSINESS_LINE_LABEL: Record<string, string> = {
  ria: "RIA",
  pms: "PMS",
  outer_pms: "Outer PMS",
};

export const CATEGORY_LABEL: Record<string, string> = {
  individual: "Individual",
  non_individual: "Non-Individual",
  nri: "NRI",
};

/** The categories each business line allows; Outer PMS has none. */
export const LINE_CATEGORIES: Record<string, string[]> = {
  ria: ["individual", "non_individual"],
  pms: ["individual", "non_individual", "nri"],
  outer_pms: [],
};

export const BUSINESS_LINES = ["ria", "pms", "outer_pms"] as const;
export type BusinessLine = (typeof BUSINESS_LINES)[number];

/** "PMS · NRI", or "Outer PMS" for a line without a category. */
export function businessLineText(line: BusinessLineOut): string {
  const name = BUSINESS_LINE_LABEL[line.businessLine] ?? line.businessLine;
  return line.category ? `${name} · ${CATEGORY_LABEL[line.category] ?? line.category}` : name;
}

export function label(map: Record<string, string>, value: string | null | undefined): string {
  if (!value) return "—";
  return map[value] ?? value;
}
