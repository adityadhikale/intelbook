// Labels and choices for advisory content (PLAN.md §9.3, §18.8). Stored values are codes.

export interface Option {
  value: string;
  label: string;
}

const options = (labels: Record<string, string>): Option[] =>
  Object.entries(labels).map(([value, label]) => ({ value, label }));

export const PRIORITY_LABEL: Record<string, string> = { high: "High", medium: "Medium", low: "Low" };
export const REVIEW_STATUS_LABEL: Record<string, string> = {
  open: "Open", discussed: "Discussed", actioned: "Actioned", closed: "Closed",
};
export const ACTION_STATUS_LABEL: Record<string, string> = {
  not_started: "Not started", in_progress: "In progress", done: "Done", dropped: "Dropped",
};
export const REQUEST_STATUS_LABEL: Record<string, string> = {
  open: "Open", pending_client: "Pending client", received: "Received", closed: "Closed",
};
export const PLAN_STATUS_LABEL: Record<string, string> = {
  draft: "Draft", active: "Active", superseded: "Superseded",
};
export const LINE_STATUS_LABEL: Record<string, string> = {
  planned: "Planned", in_progress: "In progress", deployed: "Deployed", dropped: "Dropped",
};
export const LINE_TYPE_LABEL: Record<string, string> = {
  new_money: "New money", switch: "Switch", rebalance: "Rebalance", hold: "Hold",
};

/** How far a plan line has got, worked out from the holdings. */
export const PLAN_STATE_LABEL: Record<string, string> = {
  not_started: "Not started", partly: "Partly", reached: "Reached", over: "Over target", dropped: "Dropped",
  unknown: "Not known",
};
export const BREACH_LABEL: Record<string, string> = {
  stock: "Single stock", sector: "Sector", fund_house: "Fund house",
};

export const VIEW_LABEL: Record<string, string> = {
  buy: "Buy", accumulate: "Accumulate", hold: "Hold", reduce: "Reduce", sell: "Sell", watch: "Watch",
  avoid: "Avoid",
};
export const PRIORITY_OPTIONS = options(PRIORITY_LABEL);
export const REVIEW_STATUS_OPTIONS = options(REVIEW_STATUS_LABEL);
export const ACTION_STATUS_OPTIONS = options(ACTION_STATUS_LABEL);
export const REQUEST_STATUS_OPTIONS = options(REQUEST_STATUS_LABEL);
export const PLAN_STATUS_OPTIONS = options({ draft: "Draft", active: "Active" });
export const LINE_STATUS_OPTIONS = options(LINE_STATUS_LABEL);
export const VIEW_OPTIONS = options(VIEW_LABEL);
export const LINE_TYPE_OPTIONS = options(LINE_TYPE_LABEL);

export const word = (labels: Record<string, string>, key: string | null | undefined): string =>
  key ? (labels[key] ?? key) : "—";

/** "55.000000" -> "55": the API pads its decimals. */
export const plain = (value: string | null | undefined): string =>
  !value ? "" : value.includes(".") ? value.replace(/\.?0+$/, "") : value;
