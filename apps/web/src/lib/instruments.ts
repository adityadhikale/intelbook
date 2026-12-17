// Display labels for the instrument master (PLAN.md M6, §9.4). Stored values are codes.

export const ASSET_CLASS_LABEL: Record<string, string> = {
  equity: "Equity",
  unlisted_equity: "Unlisted equity",
  mutual_fund: "Mutual fund",
  etf: "ETF",
  reit: "REIT",
  invit: "InvIT",
  us_equity: "US equity",
  offshore_fund: "Offshore fund",
  aif: "AIF",
  bond: "Bond",
  fd: "FD",
  nps: "NPS",
  cash: "Cash",
  payable: "Payable",
  structured: "Structured",
  other: "Other",
};

export const INSTRUMENT_STATUS_LABEL: Record<string, string> = {
  active: "Active",
  unverified: "Unverified",
  delisted: "Delisted",
  merged: "Merged",
};

export const ALIAS_TYPE_LABEL: Record<string, string> = {
  name: "Name",
  symbol: "Symbol",
  scheme_code: "Scheme code",
  old_name: "Old name",
  ticker: "Ticker",
};

export const SOURCE_LABEL: Record<string, string> = {
  nse: "NSE list",
  bse: "BSE list",
  amfi: "AMFI list",
  vendor: "Vendor",
  manual: "Added by hand",
  upload: "Upload",
};

export const PLAN_LABEL: Record<string, string> = { direct: "Direct", regular: "Regular" };
export const OPTION_LABEL: Record<string, string> = { growth: "Growth", idcw: "IDCW" };
export const ISIN_PATTERN = /^[A-Za-z]{2}[A-Za-z0-9]{9}[0-9]$/;
