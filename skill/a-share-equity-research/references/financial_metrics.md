# Financial Metrics

## Core Fields
- `revenue`: Operating revenue. Preferred public field: `TOTAL_OPERATE_INCOME`.
- `parent_net_profit`: Net profit attributable to parent shareholders. Preferred field: `PARENT_NETPROFIT`.
- `deducted_net_profit`: Recurring net profit after non-recurring items. Preferred field: `DEDUCT_PARENT_NETPROFIT`.
- `operating_cash_flow`: Net operating cash flow. Preferred field: `NETCASH_OPERATE`.
- `operating_cost`: Operating cost. Preferred fields: `OPERATE_COST`, `TOTAL_OPERATE_COST`.
- `total_assets`: Preferred field: `TOTAL_ASSETS`.
- `total_liabilities`: Preferred field: `TOTAL_LIABILITIES`.
- `parent_equity`: Parent-shareholder equity. Preferred fields: `TOTAL_PARENT_EQUITY`, `PARENT_EQUITY`.
- `total_equity`: Total owner equity. Preferred field: `TOTAL_EQUITY`.
- `accounts_receivable`: Preferred fields: `ACCOUNTS_RECE`, `NOTE_ACCOUNTS_RECE`.
- `inventory`: Preferred field: `INVENTORY`.
- `accounts_payable`: Preferred fields: `ACCOUNTS_PAYABLE`, `ACCOUNTS_PAY`, `NOTE_ACCOUNTS_PAYABLE`, `NOTE_ACCOUNTS_PAY`.
- `gross_margin`: Preferred fields: `XSMLL`, `MLR`.
- `net_margin`: Preferred field: `XSJLL`.
- `roe`: Preferred fields: `ROEJQ`, `ROEKCJQ`.

## Derived Metrics
- `debt_ratio = total_liabilities / total_assets * 100`.
- `operating_cash_flow_to_parent_net_profit = operating_cash_flow / abs(parent_net_profit)`.
- `accrual_profit = parent_net_profit - operating_cash_flow`.
- `accrual_ratio = accrual_profit / total_assets * 100`.
- `receivable_turnover_days = period_days * average_accounts_receivable / revenue`.
- `inventory_turnover_days = period_days * average_inventory / operating_cost`.
- `payable_turnover_days = period_days * average_accounts_payable / operating_cost`.
- `operating_cycle_days = receivable_turnover_days + inventory_turnover_days`.
- `cash_conversion_cycle_days = operating_cycle_days - payable_turnover_days`.
- `3-year CAGR = (current / base_period_three_years_ago) ** (1 / 3) - 1`.
- `ps = market_cap / revenue`.
- Approximate period growth uses the latest comparable row against the immediately prior row from the public table.

## Reporting Profile Applicability
- Industrial/general-company profile: calculate gross margin and working-capital turnover when public fields are available.
- Bank profile: do not calculate ordinary industrial cash-flow profit ratio, gross margin, inventory turnover, payable turnover, operating cycle, or cash conversion cycle. Mark those fields `not_applicable`.
- Other financial-company profile: do not force bank labels onto securities or diversified financial companies. Unless source fields clearly identify an industrial template, mark ordinary industrial cash-flow profit ratio and working-capital turnover metrics `not_applicable`.
- Insurance profile: do not calculate ordinary industrial cash-flow profit ratio, gross margin, inventory turnover, payable turnover, operating cycle, or cash conversion cycle. Mark those fields `not_applicable`.
- `not_applicable` means the field is outside the current statement template and should not be counted as a data-source failure.
- ROE fallback order: disclosed ROE indicator first, then `parent_net_profit / average_parent_equity`, then `parent_net_profit / average_total_equity`, then `parent_net_profit / average(total_assets - total_liabilities)`. Any non-disclosed fallback must be marked as estimated in the source ledger.

## Interpretation Rules
- Do not state causal conclusions from ratios alone.
- If a field is missing, say it is missing and avoid downstream conclusions that depend on it.
- Use "待核验" when source tables disagree or when public web data looks stale.
- Cash conversion, accrual ratio, turnover days, and CAGR are objective metrics. Do not convert them into automatic buy/sell, rating, or risk-score conclusions.
