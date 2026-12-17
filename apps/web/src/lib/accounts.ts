// Display labels and rules for account fields (PLAN.md M2, §9.4). Stored values are codes.

export const ACCOUNT_TYPE_LABEL: Record<string, string> = {
  demat: "Demat",
  pms: "PMS",
  mf_platform: "MF Platform",
  mf_folio: "MF Folio",
  etf_demat: "ETF Demat",
  offshore_fund: "Offshore Fund",
  us_broker: "US Broker",
  aif: "AIF",
  bank: "Bank",
  nps: "NPS",
  bond: "Bonds",
  fd: "FD",
  other: "Other",
};

export const ACCOUNT_STATUS_LABEL: Record<string, string> = { active: "Active", closed: "Closed" };

/** The sleeves CREST starts with (§9.4); a sleeve is free text, an Admin may add more. */
export const SLEEVE_SUGGESTIONS = [
  "Core Equity",
  "PMS",
  "Mutual Funds",
  "ETFs & Commodities",
  "REITs & InvITs",
  "Global",
  "Debt & Cash",
  "Alternatives",
  "Unlisted",
];

export const ACCOUNT_CODE_PATTERN = /^[A-Z0-9-]{2,20}$/;
