# IntelBook Excel Template (IB-T1.0)

Generated from `packages/template-spec/spec/IB-T1.0.json` by `python -m app.cli template-docs`. Do not edit by hand.

Spec checksum (SHA-256 of the canonical JSON): `8c6d71631e702ee07b187aa3e636f07d492a9dd2569524f0c21f32d969cd78f7`

Maximum data rows per sheet: 20,000.

Percent columns are not formatted as percentages (Excel would turn a typed 0.5 into 50%). A plain number is percentage points: 12.5 means 12.5%, 0.5 means 0.5%. A value typed with % (12.5%) is stored by Excel as the fraction 0.125 in a cell with a percent format; the upload reader checks each cell's number format to tell the two apart.

## Sheets

| # | Sheet | Purpose | Applied on upload as | Key |
|---|---|---|---|---|
| 0 | Instructions | Read-only help: how to fill, colour legend, allowed values | `ignored` |  |
| 1 | Client | Client master (one record, field in column A, value in column B) | `upsert_client` |  |
| 2 | Holders | Legal holders | `upsert_by_key` | holder_code |
| 3 | Accounts | Accounts per holder | `upsert_by_key` | account_code |
| 4 | Equity | Listed and unlisted stocks, including stocks inside PMS accounts | `holdings_snapshot` |  |
| 5 | Mutual Funds | Mutual fund holdings | `holdings_snapshot` |  |
| 6 | ETFs | Equity, gold, silver and international ETFs | `holdings_snapshot` |  |
| 7 | REITs & InvITs | Trust units | `holdings_snapshot` |  |
| 8 | Global & Offshore | US stocks, offshore funds, international ETFs held abroad | `holdings_snapshot` |  |
| 9 | Cash & Others | Bank balances, payables, FDs, bonds, other | `holdings_snapshot` |  |
| 10 | PMS Summary | PMS statement-level totals for tie-out | `upsert_by_key` | account_code, as_of_date |
| 11 | Cash Flows | Money in and out per account (optional, improves returns) | `upsert_by_key` | account_code, date, flow_type, amount, currency |
| 12 | Products & Fees | Client investments in products and fee terms | `upsert_investment` | account_code, product, start_date |
| 13 | Allocation Plan | CREST's plan for the client | `allocation_plan_version` | plan_name, plan_date |
| 14 | Review Notes | CREST review points | `by_id` | id |
| 15 | Action Plan | Actions and status | `by_id` | id |
| 16 | Data Requests | Items pending from the client | `by_id` | id |
| 17 | Notes & Reconciliation | Internal working notes | `by_id` | id |
| 18 | Summary | View only: totals by account, sleeve and asset class. Never read on upload | `ignored` |  |
| — | `_meta` (hidden) | File identification and stale check | `meta` |  |
| — | `_lists` (hidden) | Dropdown sources | `ignored` |  |

## 1. Client

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Client ID | `client_code` | R | code |  | CCL-000000 format; must match the file's Client ID for pre-filled files Pattern `^CCL-[0-9]{6}$`. | ib_clients.client_code |
| Client Name | `name` | R | text |  | Up to 200 characters | ib_clients.name |
| Client Type | `client_type` | R | code | Family, Individual, Corporate, Trust |  | ib_clients.client_type |
| Relationship Manager | `relationship_manager` |  | code | from IntelBook: Active IntelBook users (full name) | Active IntelBook user | ib_clients.relationship_manager_id |
| Risk Profile | `risk_profile` |  | code | Conservative, Moderate, Balanced, Growth, Aggressive |  | ib_clients.risk_profile |
| Default Benchmark | `default_benchmark` |  | code | from IntelBook: Benchmark list |  | ib_clients.default_benchmark_id |
| Onboarding Date | `onboarding_date` |  | date |  | Not in the future | ib_clients.onboarding_date |
| Status | `status` | R | code | Prospect, Active, Paused, Closed |  | ib_clients.status |
| Notes | `notes` |  | text |  | Up to 2,000 characters | ib_clients.notes |

## 2. Holders

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Holder Code | `holder_code` | R | code |  | 2-12 characters, A-Z 0-9 and -, uppercase; unique in the sheet Pattern `^[A-Z0-9-]{2,12}$`. | ib_holders.holder_code |
| Holder Name | `name` | R | text |  |  | ib_holders.name |
| Holder Type | `holder_type` | R | code | Individual, HUF, Company, Trust, LLP, Partnership |  | ib_holders.holder_type |
| Relation | `relation` |  | text |  | e.g. Self, Spouse, Son, HUF | ib_holders.relation |
| PAN | `pan` |  | text |  | AAAAA9999A; 4th character must match Holder Type (P individual, H HUF, C company, T trust, F LLP/partnership). Pre-filled files show XXXXXX1234: leave it unchanged to keep the stored PAN Pattern `^([A-Z]{5}[0-9]{4}[A-Z]\|X{6}([0-9]{4}\|[0-9]{3}[A-Z]))$`. | ib_holders.pan_encrypted, ib_holders.pan_last_four |
| Date of Birth | `date_of_birth` |  | date |  |  | ib_holders.date_of_birth |
| Tax Status | `tax_status` |  | code | Resident, NRI, HUF, Company, Trust, Other |  | ib_holders.tax_status |
| Notes | `notes` |  | text |  |  | ib_holders.notes |

## 3. Accounts

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code |  | 2-20 characters, A-Z 0-9 and -, uppercase; unique in the sheet Pattern `^[A-Z0-9-]{2,20}$`. | ib_accounts.account_code |
| Holder Code | `holder_code` | R | code | codes from the Holders sheet | Must exist in the Holders sheet or in IntelBook (E-207) | ib_accounts.holder_id |
| Account Label | `label` |  | text |  | e.g. Zerodha demat | ib_accounts.label |
| Account Type | `account_type` | R | code | Demat, PMS, MF Platform, MF Folio, ETF Demat, Offshore Fund, US Broker, AIF, Bank, NPS, Bonds, FD, Other |  | ib_accounts.account_type |
| Provider | `provider` | R | text |  | e.g. Zerodha, ICICI Direct, Kotak PMS, IndMoney, CAMS | ib_accounts.provider |
| External Ref | `external_ref` |  | text |  | DP ID + client ID / PMS client code / folio / broker account number. Shown masked (last 4) to Viewers | ib_accounts.external_ref |
| Depository | `depository` |  | code | NSDL, CDSL |  | ib_accounts.depository |
| Currency | `currency` | R | code | INR, USD, EUR, GBP, SGD, AED, HKD, JPY, CHF, AUD, CAD (or other) | INR, USD or another 3-letter ISO code Pattern `^[A-Z]{3}$`. | ib_accounts.currency |
| Advised (Y/N) | `is_advised` | R | Y/N | Y, N |  | ib_accounts.is_advised |
| Product | `product` |  | code | from IntelBook: CREST product list | Required when Account Type is PMS, or Offshore Fund linked to a CREST product | ib_accounts.product_id |
| Sleeve | `sleeve` |  | code | from IntelBook: Sleeve list (editable by Admin) |  | ib_accounts.sleeve |
| Status | `status` | R | code | Active, Closed |  | ib_accounts.status |
| Opened On | `opened_on` |  | date |  |  | ib_accounts.opened_on |
| Closed On | `closed_on` |  | date |  | Required if Status is Closed | ib_accounts.closed_on |
| Notes | `notes` |  | text |  |  | ib_accounts.notes |

## 4. Equity

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Instrument Name | `instrument_name` | R | text |  |  | ib_holding_lines.raw_name |
| ISIN | `isin` |  | text |  | 12 characters with a valid check digit (E-220); leave blank if unknown Pattern `^[A-Z]{2}[A-Z0-9]{9}[0-9]$`. | matching input |
| NSE Symbol / BSE Code | `exchange_symbol` |  | text |  |  | matching input |
| Listed (Y/N) | `is_listed` | R | Y/N | Y, N | N means unlisted equity | ib_instruments.asset_class |
| Quantity | `quantity` | R | number |  | 0 means closed | ib_holding_lines.quantity |
| Avg Cost (₹) | `avg_cost` |  | number |  | Unit: INR. | ib_holding_lines.avg_cost |
| Invested (₹) | `invested` | R | number |  | Unit: INR. If blank and Avg Cost is given, Quantity x Avg Cost is used (I-401) | ib_holding_lines.invested_native, ib_holding_lines.invested_inr |
| Current Price (₹) | `price` |  | number |  | Unit: INR. | ib_holding_lines.price_native |
| Current Value (₹) | `market_value` | R | number |  | Unit: INR. Unlisted may be 0 | ib_holding_lines.market_value_native, ib_holding_lines.market_value_inr |
| Sector | `sector` |  | text |  | Stored on the instrument if it has none | ib_instruments.sector |
| CREST View | `crest_view` |  | code | Buy, Accumulate, Hold, Reduce, Sell, Watch, Avoid |  | ib_client_views.view |
| 1Y Return % (reported) | `return_1y_reported` |  | percent |  |  | ib_holding_lines.extra.return_1y_reported |
| P/E (reported) | `pe_reported` |  | number |  |  | ib_holding_lines.extra.pe_reported |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  | e.g. Zerodha holdings 31-Dec | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 5. Mutual Funds

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Scheme Name | `instrument_name` | R | text |  |  | ib_holding_lines.raw_name |
| ISIN | `isin` |  | text |  | Valid ISIN (E-220) Pattern `^[A-Z]{2}[A-Z0-9]{9}[0-9]$`. | matching input |
| AMFI Code | `amfi_code` |  | whole number |  |  | matching input |
| Plan | `plan` |  | code | Direct, Regular |  | ib_instruments.plan |
| Option | `option` |  | code | Growth, IDCW |  | ib_instruments.option |
| Category | `category` |  | code | Large, Large & Mid, Mid, Small, Flexi, Multi, Focused, ELSS, Value, Index, Sectoral, Hybrid, Debt, Liquid, FoF, Other |  | ib_instruments.mf_category |
| Folio | `folio` |  | text |  |  | ib_holding_lines.extra.folio |
| Units | `quantity` | R | number |  | Up to 8 decimals; 0 means closed | ib_holding_lines.quantity |
| Invested (₹) | `invested` | R | number |  | Unit: INR. | ib_holding_lines.invested_inr |
| NAV (₹) | `price` |  | number |  | Unit: INR. | ib_holding_lines.price_native |
| Current Value (₹) | `market_value` | R | number |  | Unit: INR. | ib_holding_lines.market_value_inr |
| XIRR % (reported) | `xirr_reported` |  | percent |  |  | ib_holding_lines.xirr_reported |
| Expense Ratio % | `expense_ratio` |  | percent |  |  | ib_instruments.expense_ratio |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  |  | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 6. ETFs

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Symbol | `exchange_symbol` |  | text |  |  | matching input |
| Instrument Name | `instrument_name` | R | text |  |  | ib_holding_lines.raw_name |
| ISIN | `isin` |  | text |  | Valid ISIN (E-220) Pattern `^[A-Z]{2}[A-Z0-9]{9}[0-9]$`. | matching input |
| ETF Type | `etf_type` | R | code | Equity, Gold, Silver, International, Debt, Other |  | ib_instruments.sub_class |
| Quantity | `quantity` | R | number |  | 0 means closed | ib_holding_lines.quantity |
| Avg Cost (₹) | `avg_cost` |  | number |  | Unit: INR. | ib_holding_lines.avg_cost |
| LTP (₹) | `price` |  | number |  | Unit: INR. | ib_holding_lines.price_native |
| Invested (₹) | `invested` | R | number |  | Unit: INR. | ib_holding_lines.invested_inr |
| Current Value (₹) | `market_value` | R | number |  | Unit: INR. | ib_holding_lines.market_value_inr |
| Realised P&L (₹, reported) | `realised_pnl_reported` |  | number |  | Unit: INR. | ib_holding_lines.realised_pnl_reported |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  |  | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 7. REITs & InvITs

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Symbol | `exchange_symbol` |  | text |  |  | matching input |
| Instrument Name | `instrument_name` | R | text |  |  | ib_holding_lines.raw_name |
| ISIN | `isin` |  | text |  | Valid ISIN (E-220) Pattern `^[A-Z]{2}[A-Z0-9]{9}[0-9]$`. | matching input |
| Type | `trust_type` | R | code | REIT, InvIT |  | ib_instruments.asset_class |
| Quantity | `quantity` | R | number |  | 0 means closed | ib_holding_lines.quantity |
| Avg Cost (₹) | `avg_cost` |  | number |  | Unit: INR. | ib_holding_lines.avg_cost |
| LTP (₹) | `price` |  | number |  | Unit: INR. | ib_holding_lines.price_native |
| Invested (₹) | `invested` | R | number |  | Unit: INR. | ib_holding_lines.invested_inr |
| Current Value (₹) | `market_value` | R | number |  | Unit: INR. | ib_holding_lines.market_value_inr |
| Distribution per Unit, TTM (₹) | `distribution_ttm` |  | number |  | Unit: INR. | ib_holding_lines.extra.distribution_ttm |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  |  | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 8. Global & Offshore

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Instrument Name | `instrument_name` | R | text |  |  | ib_holding_lines.raw_name |
| ISIN / Ticker | `isin_or_ticker` |  | text |  |  | matching input |
| Type | `global_type` | R | code | US Stock, Offshore Fund, International ETF, Other |  | ib_instruments.asset_class |
| Quantity / Shares | `quantity` | R | number |  | Up to 8 decimals; 0 means closed | ib_holding_lines.quantity |
| Avg Cost (native) | `avg_cost` |  | number |  | Unit: native. | ib_holding_lines.avg_cost |
| Price / NAV (native) | `price` |  | number |  | Unit: native. | ib_holding_lines.price_native |
| Invested (native) | `invested` | R | number |  | Unit: native. | ib_holding_lines.invested_native |
| Current Value (native) | `market_value` | R | number |  | Unit: native. | ib_holding_lines.market_value_native |
| Currency | `currency` | R | code | INR, USD, EUR, GBP, SGD, AED, HKD, JPY, CHF, AUD, CAD (or other) | ISO code, e.g. USD Pattern `^[A-Z]{3}$`. | ib_holding_lines.currency |
| FX Rate to INR | `fx_rate` | R | number |  | INR per 1 unit of the currency; more than 0. INR values = native x FX rate | ib_holding_lines.fx_rate |
| Subscription Date | `subscription_date` |  | date |  | Offshore funds | ib_holding_lines.extra.subscription_date |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  |  | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 9. Cash & Others

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_snapshots.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_snapshots.as_of_date |
| Description | `instrument_name` | R | text |  | e.g. PMS bank balance, Management fee payable | ib_holding_lines.raw_name |
| Type | `cash_type` | R | code | Bank Balance, Payable, FD, Bond, NPS, Other |  | ib_instruments.asset_class |
| Invested (₹) | `invested` |  | number |  | Unit: INR. | ib_holding_lines.invested_inr |
| Current Value (₹) | `market_value` | R | number |  | Unit: INR. Payables as negative numbers (or positive with Type Payable; stored negative) | ib_holding_lines.market_value_inr |
| Currency | `currency` |  | code | INR, USD, EUR, GBP, SGD, AED, HKD, JPY, CHF, AUD, CAD (or other) | Default INR Pattern `^[A-Z]{3}$`. | ib_holding_lines.currency |
| Maturity Date | `maturity_date` |  | date |  | FD / Bond | ib_holding_lines.extra.maturity_date |
| Rate % | `rate` |  | percent |  | FD / Bond coupon | ib_holding_lines.extra.rate |
| Advised (Y/N) | `is_advised` |  | Y/N | Y, N | Blank: use the account's value | ib_holding_lines.is_advised |
| Source | `source_text` |  | text |  |  | ib_holding_lines.source_text |
| Notes | `notes` |  | text |  |  | ib_holding_lines.notes |

## 10. PMS Summary

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_pms_statement_summaries.account_id |
| As-of Date | `as_of_date` | R | date |  | Not in the future (E-210) | ib_pms_statement_summaries.as_of_date |
| Product | `product` | R | code | from IntelBook: CREST product list |  | ib_pms_statement_summaries.product_id |
| Equity Cost (₹) | `equity_cost` |  | number |  | Unit: INR. | ib_pms_statement_summaries.equity_cost |
| Equity Value (₹) | `equity_value` |  | number |  | Unit: INR. | ib_pms_statement_summaries.equity_value |
| Cash Balance (₹) | `cash_balance` |  | number |  | Unit: INR. | ib_pms_statement_summaries.cash_balance |
| Payables (₹) | `payables` |  | number |  | Unit: INR. Stored negative | ib_pms_statement_summaries.payables |
| Total Portfolio Value (₹) | `total_value` | R | number |  | Unit: INR. | ib_pms_statement_summaries.total_value |
| Realised Gain (₹, reported) | `realised_gain_reported` |  | number |  | Unit: INR. | ib_pms_statement_summaries.realised_gain_reported |
| Income (₹, reported) | `income_reported` |  | number |  | Unit: INR. | ib_pms_statement_summaries.income_reported |
| Reported Return % | `return_reported` |  | percent |  |  | ib_pms_statement_summaries.return_reported |
| Return Period | `return_period_text` |  | text |  | e.g. Since inception, FYTD | ib_pms_statement_summaries.return_period_text |
| Source | `source_text` |  | text |  |  | ib_pms_statement_summaries.source_text |

## 11. Cash Flows

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_cash_flows.account_id |
| Date | `date` | R | date |  | Not in the future | ib_cash_flows.flow_date |
| Type | `flow_type` | R | code | Deposit, Withdrawal, Fee, Dividend, Distribution, Interest, Tax |  | ib_cash_flows.flow_type |
| Amount | `amount` | R | number |  | Positive number; the direction comes from Type | ib_cash_flows.amount |
| Currency | `currency` | R | code | INR, USD, EUR, GBP, SGD, AED, HKD, JPY, CHF, AUD, CAD (or other) | Pattern `^[A-Z]{3}$`. | ib_cash_flows.currency |
| FX Rate to INR | `fx_rate` |  | number |  | Required if Currency is not INR | ib_cash_flows.fx_rate |
| Notes | `notes` |  | text |  |  | ib_cash_flows.notes |

## 12. Products & Fees

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Account Code | `account_code` | R | code | codes from the Accounts sheet |  | ib_client_investments.account_id |
| Product | `product` | R | code | from IntelBook: CREST product list |  | ib_client_investments.product_id |
| Start Date | `start_date` | R | date |  |  | ib_client_investments.start_date |
| End Date | `end_date` |  | date |  |  | ib_client_investments.end_date |
| Committed Amount (₹) | `committed_amount` |  | number |  | Unit: INR. | ib_client_investments.committed_amount |
| Subscribed Amount (₹) | `subscribed_amount` |  | number |  | Unit: INR. | ib_client_investments.subscribed_amount |
| Operation Fee % | `operation_fee_pct` |  | percent |  | Blank: product default | ib_fee_schedules.operation_fee_pct (client_investment, product_manager) |
| Management Fee % | `management_fee_pct` |  | percent |  | Blank: product default | ib_fee_schedules.management_fee_pct (client_investment, product_manager) |
| Performance Fee % | `performance_fee_pct` |  | percent |  | Blank: product default | ib_fee_schedules.performance_fee_pct (client_investment, product_manager) |
| Hurdle % | `hurdle_pct` |  | percent |  | Blank: product default | ib_fee_schedules.hurdle_pct (client_investment, product_manager) |
| High-Water Mark (Y/N) | `high_water_mark` |  | Y/N | Y, N | Blank: product default | ib_fee_schedules.high_water_mark (client_investment, product_manager) |
| CREST Fee % | `crest_fee_pct` |  | percent |  |  | ib_fee_schedules.management_fee_pct (crest_client, crest) |
| Effective From | `effective_from` | R | date |  | Fee terms that differ from the current ones start a new fee row from this date | ib_fee_schedules.effective_from |
| Notes | `notes` |  | text |  |  | ib_client_investments.notes |

## 13. Allocation Plan

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| Plan Name | `plan_name` | R | text |  |  | ib_allocation_plans.plan_name |
| Plan Date | `plan_date` | R | date |  |  | ib_allocation_plans.plan_date |
| Product / Asset Class | `target` | R | code | from IntelBook: Products, then asset classes |  | ib_allocation_plan_lines.product_id or ib_allocation_plan_lines.asset_class |
| Holder Code | `holder_code` |  | code | codes from the Holders sheet |  | ib_allocation_plan_lines.holder_id |
| Account Code | `account_code` |  | code | codes from the Accounts sheet |  | ib_allocation_plan_lines.account_id |
| Target Amount (₹ Cr) | `target_amount_cr` |  | number |  | Unit: INR crore. In crore (x 1,00,00,000). Target Amount or Target % is required (E-230) | ib_allocation_plan_lines.target_amount_inr |
| Target % | `target_pct` |  | percent |  | Target % of one plan should total 100% (W-231, within 0.5%) | ib_allocation_plan_lines.target_pct |
| Expected Return % | `expected_return_pct` |  | percent |  |  | ib_allocation_plan_lines.expected_return_pct |
| Type | `allocation_type` |  | code | New money, Switch, Rebalance, Hold |  | ib_allocation_plan_lines.line_type |
| Deployment Timeline | `deployment_timeline` |  | text |  |  | ib_allocation_plan_lines.deployment_timeline |
| Deploy By | `deploy_by_date` |  | date |  |  | ib_allocation_plan_lines.deploy_by_date |
| Status | `status` |  | code | Planned, In progress, Deployed, Dropped |  | ib_allocation_plan_lines.status |
| Notes | `notes` |  | text |  |  | ib_allocation_plan_lines.notes |

## 14. Review Notes

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| ID | `id` | system | system ID |  | Filled by IntelBook. Leave blank for a new row; never change it | ib_review_notes.id |
| Theme | `theme` | R | text |  |  | ib_review_notes.theme |
| Scope | `scope` |  | text |  |  | ib_review_notes.scope |
| What the Data Shows | `observation` |  | text |  |  | ib_review_notes.observation |
| Suggested Direction | `suggestion` |  | text |  |  | ib_review_notes.direction |
| Priority | `priority` |  | code | High, Medium, Low |  | ib_review_notes.priority |
| Meeting Date | `meeting_date` |  | date |  |  | ib_review_notes.meeting_date |
| Next Review Date | `next_review_date` |  | date |  |  | ib_review_notes.next_review_date |
| Status | `status` |  | code | Open, Discussed, Actioned, Closed |  | ib_review_notes.status |

## 15. Action Plan

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| ID | `id` | system | system ID |  | Filled by IntelBook. Leave blank for a new row; never change it | ib_action_items.id |
| Action | `action` | R | text |  |  | ib_action_items.title |
| Detail | `detail` |  | text |  |  | ib_action_items.detail |
| Owner | `owner` |  | text | from IntelBook: Active IntelBook users (full name) | IntelBook user or free text | ib_action_items.owner_user_id, ib_action_items.owner_text |
| Timing | `timing` |  | text |  |  | ib_action_items.timing |
| Due Date | `due_date` |  | date |  |  | ib_action_items.due_date |
| Linked Review ID | `review_id` |  | text |  | ID from the Review Notes sheet | ib_action_items.review_note_id |
| Priority | `priority` |  | code | High, Medium, Low |  | ib_action_items.priority |
| Status | `status` | R | code | Not started, In progress, Done, Dropped |  | ib_action_items.status |

## 16. Data Requests

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| ID | `id` | system | system ID |  | Filled by IntelBook. Leave blank for a new row; never change it | ib_data_requests.id |
| Item | `item` | R | text |  |  | ib_data_requests.item |
| Requested On | `requested_on` |  | date |  |  | ib_data_requests.requested_on |
| Due Date | `due_date` |  | date |  |  | ib_data_requests.due_date |
| Status | `status` | R | code | Open, Pending client, Received, Closed |  | ib_data_requests.status |
| Resolved On | `resolved_on` |  | date |  |  | ib_data_requests.resolved_on |

## 17. Notes & Reconciliation

| Column | Key | Required | Type | Allowed values | Rule | Maps to |
|---|---|---|---|---|---|---|
| ID | `id` | system | system ID |  | Filled by IntelBook. Leave blank for a new row; never change it | ib_reconciliation_notes.id |
| Topic | `topic` | R | text |  |  | ib_reconciliation_notes.topic |
| Account Code | `account_code` |  | code | codes from the Accounts sheet |  | ib_reconciliation_notes.account_id |
| Related Sheet | `related_sheet` |  | code | Client, Holders, Accounts, Equity, Mutual Funds, ETFs, REITs & InvITs, Global & Offshore, Cash & Others, PMS Summary, Cash Flows, Products & Fees, Allocation Plan (or other) |  | ib_reconciliation_notes.related_sheet |
| Discrepancy Type | `discrepancy_type` |  | code | Missing data, Value mismatch, Double count, Identity, Other |  | ib_reconciliation_notes.discrepancy_type |
| Note | `note` | R | text |  |  | ib_reconciliation_notes.note |
| Resolution | `resolution` |  | text |  |  | ib_reconciliation_notes.resolution |
| Resolved On | `resolved_on` |  | date |  |  | ib_reconciliation_notes.resolved_at |

## Lists

| List | Source | Values (label → stored value) |
|---|---|---|
| `client_types` | fixed | Family → `family`, Individual → `individual`, Corporate → `corporate`, Trust → `trust` |
| `client_statuses` | fixed | Prospect → `prospect`, Active → `active`, Paused → `paused`, Closed → `closed` |
| `risk_profiles` | fixed | Conservative → `conservative`, Moderate → `moderate`, Balanced → `balanced`, Growth → `growth`, Aggressive → `aggressive` |
| `users` | IntelBook | Active IntelBook users (full name) |
| `benchmarks` | IntelBook | Benchmark list |
| `products` | IntelBook | CREST product list |
| `asset_classes` | fixed | Equity → `equity`, Unlisted Equity → `unlisted_equity`, Mutual Fund → `mutual_fund`, ETF → `etf`, REIT → `reit`, InvIT → `invit`, US Equity → `us_equity`, Offshore Fund → `offshore_fund`, AIF → `aif`, Bond → `bond`, FD → `fd`, NPS → `nps`, Cash → `cash`, Payable → `payable`, Structured → `structured`, Other → `other` |
| `plan_targets` | combined | Products, then asset classes (`products` + `asset_classes`) |
| `sleeves` | IntelBook | Sleeve list (editable by Admin); defaults: Core Equity, PMS, Mutual Funds, ETFs & Commodities, REITs & InvITs, Global, Debt & Cash, Alternatives, Unlisted |
| `holder_codes` | this file | Holders sheet, column `holder_code` |
| `account_codes` | this file | Accounts sheet, column `account_code` |
| `holder_types` | fixed | Individual → `individual`, HUF → `huf`, Company → `company`, Trust → `trust`, LLP → `llp`, Partnership → `partnership` |
| `tax_statuses` | fixed | Resident → `resident`, NRI → `nri`, HUF → `huf`, Company → `company`, Trust → `trust`, Other → `other` |
| `account_types` | fixed | Demat → `demat`, PMS → `pms`, MF Platform → `mf_platform`, MF Folio → `mf_folio`, ETF Demat → `etf_demat`, Offshore Fund → `offshore_fund`, US Broker → `us_broker`, AIF → `aif`, Bank → `bank`, NPS → `nps`, Bonds → `bond`, FD → `fd`, Other → `other` |
| `depositories` | fixed | NSDL → `nsdl`, CDSL → `cdsl` |
| `currencies` | fixed (others allowed) | INR → `INR`, USD → `USD`, EUR → `EUR`, GBP → `GBP`, SGD → `SGD`, AED → `AED`, HKD → `HKD`, JPY → `JPY`, CHF → `CHF`, AUD → `AUD`, CAD → `CAD` |
| `yes_no` | fixed | Y → `Y`, N → `N` |
| `account_statuses` | fixed | Active → `active`, Closed → `closed` |
| `views` | fixed | Buy → `buy`, Accumulate → `accumulate`, Hold → `hold`, Reduce → `reduce`, Sell → `sell`, Watch → `watch`, Avoid → `avoid` |
| `mf_plans` | fixed | Direct → `direct`, Regular → `regular` |
| `mf_options` | fixed | Growth → `growth`, IDCW → `idcw` |
| `mf_categories` | fixed | Large → `large`, Large & Mid → `large_mid`, Mid → `mid`, Small → `small`, Flexi → `flexi`, Multi → `multi`, Focused → `focused`, ELSS → `elss`, Value → `value`, Index → `index`, Sectoral → `sectoral`, Hybrid → `hybrid`, Debt → `debt`, Liquid → `liquid`, FoF → `fof`, Other → `other` |
| `etf_types` | fixed | Equity → `equity`, Gold → `gold`, Silver → `silver`, International → `international`, Debt → `debt`, Other → `other` |
| `reit_types` | fixed | REIT → `reit`, InvIT → `invit` |
| `global_types` | fixed | US Stock → `us_equity`, Offshore Fund → `offshore_fund`, International ETF → `etf`, Other → `other` |
| `cash_types` | fixed | Bank Balance → `cash`, Payable → `payable`, FD → `fd`, Bond → `bond`, NPS → `nps`, Other → `other` |
| `cash_flow_types` | fixed | Deposit → `deposit`, Withdrawal → `withdrawal`, Fee → `fee`, Dividend → `dividend`, Distribution → `distribution`, Interest → `interest`, Tax → `tax` |
| `allocation_types` | fixed | New money → `new_money`, Switch → `switch`, Rebalance → `rebalance`, Hold → `hold` |
| `allocation_statuses` | fixed | Planned → `planned`, In progress → `in_progress`, Deployed → `deployed`, Dropped → `dropped` |
| `priorities` | fixed | High → `high`, Medium → `medium`, Low → `low` |
| `review_statuses` | fixed | Open → `open`, Discussed → `discussed`, Actioned → `actioned`, Closed → `closed` |
| `action_statuses` | fixed | Not started → `not_started`, In progress → `in_progress`, Done → `done`, Dropped → `dropped` |
| `request_statuses` | fixed | Open → `open`, Pending client → `pending_client`, Received → `received`, Closed → `closed` |
| `discrepancy_types` | fixed | Missing data → `missing_data`, Value mismatch → `value_mismatch`, Double count → `double_count`, Identity → `identity`, Other → `other` |
| `data_sheets` | fixed (others allowed) | Client → `client`, Holders → `holders`, Accounts → `accounts`, Equity → `equity`, Mutual Funds → `mutual_funds`, ETFs → `etfs`, REITs & InvITs → `reits_invits`, Global & Offshore → `global_offshore`, Cash & Others → `cash_others`, PMS Summary → `pms_summary`, Cash Flows → `cash_flows`, Products & Fees → `products_fees`, Allocation Plan → `allocation_plan` |

## Asset classes allowed per holdings sheet

- Equity: `equity`, `unlisted_equity`
- Mutual Funds: `mutual_fund`
- ETFs: `etf`
- REITs & InvITs: `reit`, `invit`
- Global & Offshore: `us_equity`, `offshore_fund`, `etf`, `other`
- Cash & Others: `cash`, `payable`, `fd`, `bond`, `nps`, `other`

## `_meta` fields

| Key | Meaning |
|---|---|
| `template_version` | Template version, e.g. IB-T1.0 |
| `client_code` | Client ID the file was made for (blank for a new client) |
| `data_version` | The client's data version when the file was made (stale check) |
| `mode` | blank, current or next |
| `exported_at` | When the file was made (UTC, ISO 8601) |
| `exported_by` | User ID that made the file |
| `spec_checksum` | SHA-256 of the canonical spec JSON |
| `file_nonce` | Random value unique to this file |
