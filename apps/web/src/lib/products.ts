// Display labels and rules for products, investments and fee terms (PLAN.md M8, §9.4).
// Stored values are codes.

export const BUSINESS_LINE_LABEL: Record<string, string> = {
  ria: "RIA",
  pms: "PMS",
  outer_pms: "Outer PMS",
};

export const PRODUCT_TYPE_LABEL: Record<string, string> = {
  pms: "PMS",
  offshore_fund: "Offshore fund",
  aif: "AIF",
  mf: "Mutual fund",
  advisory: "Advisory",
  other: "Other",
};

export const PRODUCT_STATUS_LABEL: Record<string, string> = { active: "Active", closed: "Closed" };

export const INVESTMENT_STATUS_LABEL: Record<string, string> = {
  committed: "Committed",
  active: "Active",
  redeemed: "Redeemed",
};

export const FEE_PARTY_LABEL: Record<string, string> = {
  product_manager: "Product manager",
  crest: "CREST",
};

export const CRYSTALLISATION_LABEL: Record<string, string> = {
  annual: "Annual",
  on_exit: "On exit",
};

/** "2.0000" becomes "2%", "1.5000" becomes "1.5%"; empty stays a dash. */
export function formatPct(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (Number.isNaN(n)) return "—";
  return `${Number.parseFloat(n.toFixed(4))}%`;
}

/** "1000000.5000" becomes "10,00,000.5" in Indian grouping; empty stays a dash. */
export function formatAmount(value: string | number | null | undefined): string {
  if (value === null || value === undefined || value === "") return "—";
  const n = Number(value);
  if (Number.isNaN(n)) return "—";
  return new Intl.NumberFormat("en-IN", { maximumFractionDigits: 4 }).format(n);
}
