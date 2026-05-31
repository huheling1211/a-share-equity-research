# Public Data Sources

This skill is designed for absolute zero-threshold usage.

## Forbidden
- Do not use token-gated, paid, points-based, or registration-only providers.
- Do not read local private config files for data credentials.
- Do not require users to create any account before generating a report.

## Primary Financial Layer: Direct EastMoney
- Use direct EastMoney HSF10 report-period endpoints first in quick mode because they are public, unauthenticated, and can fetch the minimum report-date window needed for YoY and 3-year CAGR.
- Fetch income statement, balance sheet, and cash-flow statement concurrently.
- Keep the selected report-date window small by default; do not fetch the full historical table unless a fallback path needs it.

## AkShare Layer
- Use AkShare because it is open source and pip-installable, but treat it as a wrapper/fallback or benchmark path for financial statements when direct EastMoney already returns the required sheets.
- Current v1 interfaces:
  - `stock_individual_info_em`
  - direct Tencent quote/valuation endpoints for quick price, PE(TTM), PB, total market cap, float market cap, and peer valuation fallback
  - direct Sina quote/history endpoints for quick price/name/history fallback
  - `stock_profit_sheet_by_yearly_em` for annual reports
  - `stock_balance_sheet_by_yearly_em` for annual reports
  - `stock_cash_flow_sheet_by_yearly_em` for annual reports
  - `stock_profit_sheet_by_quarterly_em` for quarterly reports when needed
  - `stock_cash_flow_sheet_by_quarterly_em` for quarterly reports when needed
  - `stock_balance_sheet_by_report_em` as quarterly balance-sheet fallback
  - `stock_financial_analysis_indicator_em`
  - `stock_zh_a_disclosure_report_cninfo`
  - `stock_main_stock_holder` in full mode

## Legal Disclosure: CNINFO
- Use CNINFO announcements for annual reports, quarterly reports, and major disclosures.
- v1 retrieves announcement titles, dates, and links through AkShare wrappers.
- If later PDF extraction is added, cite the PDF title and announcement date.

## Financial Tables: EastMoney Public Data
- Use direct EastMoney public endpoints first for income statement, balance sheet, and cash-flow statement.
- Use AkShare EastMoney wrappers as a fallback or optional benchmark path.
- Annual reports use yearly EastMoney financial-statement endpoints.
- First-quarter, half-year, and third-quarter reports use quarterly/report-period endpoints and preserve the standard A-share cumulative reporting convention.
- These are public web interfaces and can change without warning.
- Field mapping must be defensive and missing fields must be reported.
- Classify the reporting profile before calling a field missing:
  - Industrial/general companies use ordinary operating-cost, receivable, inventory, payable, gross-margin, and working-capital turnover metrics.
  - Banks, insurers, securities firms, and other financial companies use financial-industry statement templates; ordinary industrial working-capital and gross-margin fields should be marked `not_applicable`, not treated as source failures.
  - Required cross-industry fields remain required: revenue/operating income, parent net profit, operating cash flow, total assets, total liabilities, PE, PB, market cap, and latest price.
- Cross-check EastMoney `companyType` against actual numeric statement fields. If the two disagree, use the field-based profile and record the conflict in `financial.reporting_profile`.

## Quote And Valuation: Tencent Public Endpoint
- Use `https://qt.gtimg.cn/q=<market><code>` in quick mode before slower EastMoney profile calls.
- Parse only stable report fields needed by the dashboard: latest price, change percent, turnover, PE(TTM), PB, float market cap, total market cap, and stock name.
- The endpoint is unauthenticated and supports batched symbols, which keeps peer valuation fast.
- Treat field positions defensively; empty strings must remain empty and must not be fabricated.
- Compare Sina quote availability and timing, but prefer Tencent when it returns the richer quote/valuation batch.

## Peer Selection
- Explicit `--peers` values always override automatic peer selection.
- When `--peers` is omitted, try EastMoney public stock profile `f127` for target industry, match it to an EastMoney industry board, fetch board constituents, and select peers nearest to the target company's market capitalization.
- `quick` mode should use short timeouts for automatic peer discovery so the report does not block on non-core peer metadata.
- If automatic industry peer selection fails, use the bundled `assets/industry_peers.json` snapshot as the offline fallback and record `peers.snapshot_group`. Built-in groups may be used only after that as labeled sample fallbacks for common demo stocks; source records must use `peers.sample_group`, not imply market-wide coverage.
- If no explicit, automatic, or sample peers are available, leave the peer table empty and report the missing peer source instead of fabricating peers.

## Listed Universe: CNINFO Public Stock List
- Use `https://www.cninfo.com.cn/new/data/szse_stock.json` to fill stock name, CNINFO org id, A-share category, and listed-category status when available.
- Do not use the slower CNINFO profile endpoint in quick mode unless it has a hard timeout.

## Research Reports
- Do not fetch sell-side research reports in v1.
- If users need analyst-opinion material later, make it an explicit full-mode extension with a short timeout and clear "opinion source" labeling.

## Fallback Policy
- If a source fails, continue generating the report with missing-field notes.
- If price data fails, still produce the financial report and mark price/valuation fields missing.
- If financial tables fail, still produce company snapshot, announcement table, and data-quality notes.
- Do not silently substitute synthetic data unless `--demo` is explicitly set.
- In non-demo mode, never fall back to bundled demo financial data.
- In `quick` mode, prefer bounded direct public endpoints and report missing fields when they fail; do not block on slow AkShare financial fallbacks. Use `full` mode for slower fallback enrichment.
