---
name: a-share-equity-research
description: Generate zero-threshold A-share earnings and equity research reports with source-tracked public data, investment-banking-blue HTML dashboards, and PNG charts. Use when the user asks to analyze an A-share company, annual report, quarterly report, financial statements, valuation, peer comparison, public announcements, or asks for phrases like "分析 600519 2025 年报", "比亚迪 2026Q1 财报投研分析", "输出 HTML 投研简报", or "A 股财报级投研分析".
---

# A-Share Equity Research

## Workflow
1. Parse the user's request into stock code/name, report period, peers, output format, and depth.
2. Prefer the bundled script:
   ```bash
   python3 scripts/build_report.py "分析 600519 2025 年报" --format html --depth quick
   python3 scripts/build_report.py "分析 600519 2025 一季报" --format html --depth quick
   python3 scripts/build_report.py "分析 600519" --period 2025Q3 --format html --depth quick
   ```
3. Use `--demo` first when testing environment setup or chart rendering.
4. Read `references/public_data_sources.md` before changing data-source behavior.
5. Read `references/report_framework.md` before changing report structure.
6. Read `references/financial_metrics.md` before adding or interpreting metrics.

## Data Rules
- Do not use token-gated providers, paid databases, registration-only APIs, or points-based APIs.
- Do not read `tushare_token`, `config.json`, or private trading account state.
- Use public web data through AkShare, CNINFO, EastMoney, Sina, or Tencent fallbacks.
- Write field-level provenance to `*_data_sources.json`.
- If a field is unavailable, mark it missing and list it in `*_missing_fields.md`; never infer a hard conclusion from missing data.
- Do not fetch sell-side research reports in v1; use statutory announcements and public financial tables only.

## Output Rules
- Default output directory: the project or installed skill `output/` directory; use `--output-dir` to override.
- Default report format: self-contained HTML plus PNG charts.
- Support standard report periods: `YYYYA` annual report, `YYYYQ1` first-quarter report, `YYYYQ2` half-year report, and `YYYYQ3` third-quarter report.
- Quarterly figures follow A-share cumulative report conventions: Q1, H1, and first three quarters.
- If the user does not provide `--peers`, first try public EastMoney industry-board peer discovery, then the bundled `assets/industry_peers.json` offline snapshot, and only then labeled built-in sample groups for common demo stocks. Explicit `--peers` overrides automatic selection.
- Keep the style close to Classic Investment Banking Blue: deep navy header, cool gray background, pale blue panels, champagne highlights, dense KPI cards and charts.
- A-share price colors: red for gains, green for losses.
- Use system-level label collision avoidance for charts; peer valuation points should directly label company names instead of numbered legends.

## Script Entrypoints
- `scripts/build_report.py`: parse request, fetch data, validate fields, render charts, and build HTML/Markdown.
- `scripts/fetch_public_data.py`: zero-threshold public data collection and fallbacks.
- `scripts/validate_data.py`: required-field checks, anomaly checks, missing-field report, source ledger.
- `scripts/render_charts.py`: PNG chart rendering with matplotlib only.
- `scripts/quality_check.py`: offline open-source quality gate for demo rendering, banned-string checks, and artifact checks.
- `scripts/generate_industry_snapshot.py`: offline snapshot generator for peer discovery fallback.
