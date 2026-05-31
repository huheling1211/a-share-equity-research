# Report Framework

Use this fixed eight-module structure for A-share earnings reports.

## 1. 公司快照
- Name, code, industry, listing status, latest price, market capitalization, valuation.
- If latest market data is unavailable, show the company identity and mark pricing fields missing.

## 2. 财报总览
- Revenue, parent net profit, deducted parent net profit, gross margin, net margin, ROE.
- Report units clearly. Default internal units are raw CNY values from public tables.

## 3. 三张表分析
- Income statement: revenue, profit, profit growth where available.
- Balance sheet: assets, liabilities, receivables, inventory, payables when available.
- Cash-flow statement: operating cash flow, investment cash flow, financing cash flow when available.

## 4. 经营质量
- Compare operating cash flow against parent net profit.
- Show accrual profit and accrual profit as a percentage of total assets when source fields allow calculation.
- Note receivables, inventory, payables, and working-capital turnover days when present.
- For banks, insurers, securities firms, and other financial companies, present operating cash flow as a source field but mark ordinary industrial cash-flow profit ratio and working-capital turnover metrics as not applicable.
- Present metrics as objective financial facts; do not assign ratings or automatic risk scores.

## 5. 成长与盈利能力
- Revenue growth, profit growth, deducted-net-profit growth, 3-year CAGR, margin trend, ROE trend.
- Use trend language only when at least two comparable periods exist.

## 6. 估值与对比
- PE, PB, PS, market capitalization, peer comparison.
- Peer comparison is descriptive, not a buy/sell signal.

## 7. 公告 / 公开信息
- Prefer CNINFO announcements for legal disclosure.
- Do not fetch sell-side research reports in v1. They are slower, less auditable, and not required for the report's factual backbone.

## 8. 数据缺口与待验证问题
- List missing fields, stale data, source failures, and items requiring manual review.
- Never hide missing data.
- Do not generate automatic risk alerts, scores, or investment recommendations.
